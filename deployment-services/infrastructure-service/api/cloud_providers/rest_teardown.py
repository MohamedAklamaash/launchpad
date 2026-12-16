"""Provider-neutral pieces of a REST-driven TeardownPort (GCP, Azure): cost tables as data, one HTTP
client that turns cloud answers into the port's outcomes, and the delete-in-passes loop.

Outcomes: 404 is "already gone"; 403 is AccessRequired (the customer must refresh the policy), unless
the API is simply off, in which case nothing of that kind can exist; "in use" / 409 / 412 is a
dependency still draining, retried on the next pass and finally raised as Retryable.
Never run against a real account: mock-verified only (docs/TEARDOWN.md).
"""
import json
from functools import cache
from pathlib import Path

from api.cloud_providers.teardown import AccessRequired, Resource, Retryable

HTTP_TIMEOUT_SECONDS = 30
_API_OFF = ("SERVICE_DISABLED", "has not been used in project", "is disabled", "MissingSubscriptionRegistration")
_IN_USE = ("resourceInUseByAnotherResource", "in use", "InUse", "being used", "still using", "Conflict",
           "AnotherOperationInProgress", "operationInProgress", "ResourceNotReady")
RETRY_AFTER_SECONDS = 60


class NotFound(Exception):
    pass


class ApiOff(Exception):
    pass


class InUse(Exception):
    pass


class CloudError(Exception):
    pass


@cache
def costs(provider_dir: str) -> dict:
    """{kind: usd_per_day} and the billable set, from <provider>/teardown_costs.json."""
    data = json.loads((Path(provider_dir) / "teardown_costs.json").read_text())
    return {"per_day": data["per_day"], "billable": frozenset(data["billable"])}


def priced(table: dict, short_kind: str, **fields) -> Resource:
    per_day = table["per_day"].get(short_kind)
    billable = short_kind in table["billable"]
    return Resource(usd_per_day=per_day if billable else 0.0, billable=billable, **fields)


class RestClient:
    def __init__(self, token, session=None):
        import requests

        self._token = token
        self.session = session or requests.Session()

    def call(self, method, url, *, params=None, body=None):
        response = self.session.request(
            method, url, params=params, json=body, timeout=HTTP_TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {self._token()}"},
        )
        if response.status_code < 300:
            return response.json() if response.content else {}
        text = response.text or ""
        if response.status_code == 404:
            raise NotFound(text[:300])
        if any(marker in text for marker in _API_OFF):
            raise ApiOff(text[:300])
        if response.status_code == 403:
            raise AccessRequired(f"{method} {url.split('?')[0]} was denied: {text[:300]}")
        if response.status_code in (409, 412) or any(marker in text for marker in _IN_USE):
            raise InUse(text[:300])
        raise CloudError(f"{method} {url.split('?')[0]} failed with HTTP {response.status_code}: {text[:300]}")


class Scan:
    """Read-only listing across scopes: what failed to list is unchecked, an API that is off is checked."""

    def __init__(self):
        self.checked, self.unchecked = [], []

    def run(self, scope, fn):
        try:
            found = fn()
        except (NotFound, ApiOff):
            self.checked.append(scope)
            return []
        except (AccessRequired, CloudError, InUse) as e:
            self.unchecked.append(f"{scope}: {str(e)[:120]}")
            return []
        self.checked.append(scope)
        return found


def delete_in_order(ctx, resources, delete):
    """One pass over `resources` in their order; `delete(resource)` performs the call. Returns the
    outcomes; raises Retryable when something is still in use, so the orchestrator re-queues the step.
    A delete the cloud refuses for another reason stays `present` with the reason: verify then lists it
    with its manual commands instead of the run stopping."""
    outcomes, waiting = [], []
    for resource in resources:
        try:
            delete(resource)
            done = resource.with_status("deleted")
        except (NotFound, ApiOff):
            done = resource.with_status("deleted", "already gone")
        except InUse as e:
            waiting.append(resource.name or resource.id)
            done = resource.with_status("failed", f"still in use: {str(e)[:160]}")
        except CloudError as e:
            done = resource.with_status("present", f"could not delete: {str(e)[:280]}")
        ctx.emit(done)
        outcomes.append(done)
    if waiting:
        raise Retryable(f"{len(waiting)} resource(s) still in use: {', '.join(waiting[:5])}", RETRY_AFTER_SECONDS)
    return outcomes


def sweep_until_empty(ctx, scan, delete):
    """Delete everything `scan()` finds, then list again: cloud deletes are asynchronous, so while
    anything is still listed the step raises Retryable and the orchestrator runs it again later."""
    found = scan()
    if not found:
        return []
    outcomes = delete_in_order(ctx, found, delete)
    refused = {r.id for r in outcomes if r.status == "present"}
    remaining = [r for r in scan() if r.id not in refused]
    if remaining:
        names = ", ".join(r.name or r.id for r in remaining[:5])
        raise Retryable(f"{len(remaining)} deletion(s) still running: {names}", RETRY_AFTER_SECONDS)
    return outcomes
