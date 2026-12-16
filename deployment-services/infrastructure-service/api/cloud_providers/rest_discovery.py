"""Provider-neutral pieces of a REST-driven DiscoveryPort (GCP, Azure): one bearer-token GET client
whose outcomes are the port's SectionAccess states, page loops bounded by the scope, the optional
per-day cost table shared with the teardown port, and the launchpad_managed check.

Nothing here writes. A 401/403 is "denied" (data, not an exception), a disabled API or an unknown
resource type is "unsupported", a timeout is "timeout", anything else is "error"; the inventory keeps
filling the other sections. Response bodies never reach a log or an error message in full.
"""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from api.cloud_providers import discovery as d

HTTP_TIMEOUT_SECONDS = 10
_API_OFF = ("SERVICE_DISABLED", "has not been used in project", "is disabled", "MissingSubscriptionRegistration",
            "NoRegisteredProviderFound", "InvalidResourceType")


class ReadDenied(Exception):
    pass


class ReadUnsupported(Exception):
    pass


class ReadTimeout(Exception):
    pass


class ReadFailed(Exception):
    pass


class RestReader:
    """GET-only client with a bearer token supplied by a callable (so a token refreshed mid-run is
    picked up) and the time budget of one DiscoveryScope."""

    def __init__(self, token, scope: d.DiscoveryScope, session=None):
        import requests

        self._token = token
        self.scope = scope
        self.session = session or requests.Session()

    def get(self, url: str, params: dict | None = None) -> dict:
        import requests

        remaining = self.scope.remaining_seconds()
        if remaining <= 0:
            raise ReadTimeout("discovery time budget exhausted")
        try:
            response = self.session.get(
                url, params=params, timeout=min(HTTP_TIMEOUT_SECONDS, max(1.0, remaining)),
                headers={"Authorization": f"Bearer {self._token()}", "Accept": "application/json"},
            )
        except requests.Timeout:
            raise ReadTimeout(f"GET {url.split('?')[0]} timed out") from None
        except requests.RequestException as e:
            raise ReadFailed(f"GET {url.split('?')[0]} failed: {type(e).__name__}") from None
        if response.status_code < 300:
            try:
                return response.json() if response.content else {}
            except ValueError:
                raise ReadFailed(f"GET {url.split('?')[0]} returned a body that is not JSON") from None
        text = response.text or ""
        if response.status_code == 404 or any(marker in text for marker in _API_OFF):
            raise ReadUnsupported(f"HTTP {response.status_code}")
        if response.status_code in (401, 403):
            raise ReadDenied(f"HTTP {response.status_code}")
        raise ReadFailed(f"GET {url.split('?')[0]} failed with HTTP {response.status_code}")

    def pages(self, url: str, key: str, params: dict | None = None, *, token_field="nextPageToken",
              token_param="pageToken", next_link=None):
        """Yields items across pages: GCP-style (nextPageToken) or Azure-style (nextLink URL)."""
        params = dict(params or {})
        while True:
            page = self.get(url, params)
            yield from page.get(key) or []
            if next_link is not None:
                url = page.get(next_link)
                if not url:
                    return
                params = {}
                continue
            token = page.get(token_field)
            if not token:
                return
            params[token_param] = token


def access_for(category: str, exc: Exception, *, region=None, actions=()) -> d.SectionAccess:
    """Turn one read failure into the SectionAccess row the dashboard renders."""
    if isinstance(exc, ReadDenied):
        status, message = d.ACCESS_DENIED, "Launchpad's role is not allowed to list these."
    elif isinstance(exc, ReadUnsupported):
        status, message = d.ACCESS_UNSUPPORTED, "The service's API is not enabled here, so nothing of this kind exists."
    elif isinstance(exc, ReadTimeout):
        status, message = d.ACCESS_TIMEOUT, "Listing these took too long; try again."
    else:
        status, message = d.ACCESS_ERROR, str(exc)[:200]
    return d.SectionAccess(category=category, status=status, region=region, actions=tuple(actions), message=message)


def ok(category: str, *, region=None) -> d.SectionAccess:
    return d.SectionAccess(category=category, status=d.ACCESS_OK, region=region)


class Collector:
    """Accumulates one section: items up to the scope's cap, one access row per read."""

    def __init__(self, category: str, label: str, scope: d.DiscoveryScope):
        self.category = category
        self.label = label
        self.scope = scope
        self.items: list = []
        self.access: list = []
        self.truncated = False

    def add(self, item: d.InventoryItem) -> bool:
        """Returns False once the cap is reached (the caller stops listing)."""
        if len(self.items) >= self.scope.max_items_per_section:
            self.truncated = True
            return False
        self.items.append(item)
        return True

    def read(self, fn, *, region=None, actions=()) -> None:
        """Runs one listing; a failure becomes an access row instead of propagating."""
        try:
            fn()
        except (ReadDenied, ReadUnsupported, ReadTimeout, ReadFailed) as e:
            self.access.append(access_for(self.category, e, region=region, actions=actions))
            return
        self.access.append(ok(self.category, region=region))

    def section(self) -> d.Section:
        return d.Section(category=self.category, label=self.label, items=tuple(self.items),
                         access=tuple(self.access), truncated=self.truncated)


@cache
def cost_table(provider_dir: str) -> dict:
    """{kind: usd_per_day} from <provider>/teardown_costs.json when the teardown port's table exists
    next to the policy data; an empty table otherwise (no estimate shown)."""
    path = Path(provider_dir) / "teardown_costs.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text())
    billable = set(data.get("billable", []))
    return {kind: float(per_day) for kind, per_day in data.get("per_day", {}).items() if kind in billable}


def monthly_estimate(provider_dir: str, kind: str) -> float | None:
    per_day = cost_table(provider_dir).get(kind)
    return round(per_day * 30, 2) if per_day is not None else None


def managed_by(tags: dict | None, *, infra_key: str, managed_keys: tuple) -> tuple[bool, str | None]:
    """(launchpad_managed, launchpad_infra_id) from a resource's labels or tags: the infrastructure
    tag names the infrastructure; a managed flag alone marks a Launchpad resource of unknown origin."""
    tags = tags if isinstance(tags, dict) else {}
    infra_id = tags.get(infra_key)
    if infra_id:
        return True, str(infra_id)
    if any(str(tags.get(key, "")).lower() in ("true", "launchpad") for key in managed_keys):
        return True, None
    return False, None


def iso(value) -> str | None:
    return str(value) if value else None
