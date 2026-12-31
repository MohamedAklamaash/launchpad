import json
from functools import cache
from pathlib import Path

from api.cloud_providers.teardown import (
    AccessRequired,
    Resource,
    Retryable,
    TeardownUnavailable,
)

HTTP_TIMEOUT_SECONDS = 30
_API_OFF = ("SERVICE_DISABLED", "accessNotConfigured", "MissingSubscriptionRegistration")
_IN_USE = ("resourceInUseByAnotherResource", "in use", "InUse", "being used", "still using", "Conflict",
           "AnotherOperationInProgress", "operationInProgress", "ResourceNotReady", "FAILED_PRECONDITION",
           "already being deleted", "is being deleted")
_TRANSIENT_STATUS = (409, 412, 429, 500, 502, 503, 504)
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
    data = json.loads((Path(provider_dir) / "teardown_costs.json").read_text())
    return {"per_day": data["per_day"], "billable": frozenset(data["billable"])}


def priced(table: dict, short_kind: str, **fields) -> Resource:
    per_day = table["per_day"].get(short_kind)
    billable = short_kind in table["billable"]
    return Resource(usd_per_day=per_day if billable else 0.0, billable=billable, **fields)


def unavailable_on_failure(token):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    def get():
        try:
            return token()
        except ProvisioningUnavailable as e:
            raise TeardownUnavailable(str(e)) from None

    return get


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
            try:
                return response.json() if response.content else {}
            except ValueError:
                return {}
        text = response.text or ""
        if response.status_code == 404:
            raise NotFound(text[:300])
        if any(marker in text for marker in _API_OFF):
            raise ApiOff(text[:300])
        if response.status_code == 403:
            raise AccessRequired(f"{method} {url.split('?')[0]} was denied: {text[:300]}")
        if response.status_code in _TRANSIENT_STATUS or any(marker in text for marker in _IN_USE):
            raise InUse(text[:300])
        raise CloudError(f"{method} {url.split('?')[0]} failed with HTTP {response.status_code}: {text[:300]}")


class Scan:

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


def sweep_until_empty(ctx, scan, delete, *, last=lambda resource: False):
    found = scan()
    if not found:
        return []
    outcomes = delete_in_order(ctx, [r for r in found if not last(r)], delete)
    refused = {r.id for r in outcomes if r.status == "present"}
    remaining = [r for r in scan() if r.id not in refused]
    _raise_if_running([r for r in remaining if not last(r)])
    if refused:
        return outcomes
    outcomes += delete_in_order(ctx, [r for r in remaining if last(r)], delete)
    refused |= {r.id for r in outcomes if r.status == "present"}
    _raise_if_running([r for r in scan() if r.id not in refused])
    return outcomes


def _raise_if_running(remaining):
    if remaining:
        names = ", ".join(r.name or r.id for r in remaining[:5])
        raise Retryable(f"{len(remaining)} deletion(s) still running: {names}", RETRY_AFTER_SECONDS)
