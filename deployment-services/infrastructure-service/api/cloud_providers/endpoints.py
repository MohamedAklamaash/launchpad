"""Where a provider's control-plane APIs live, as data: `<provider>/endpoints.json` names each
service's base URL. Production always talks to the real hosts. A test deployment may point one
provider at a local emulator with `CLOUD_API_ENDPOINT_URL_<PROVIDER>` (e.g.
`CLOUD_API_ENDPOINT_URL_GCP=http://127.0.0.1:8601`): every service of that provider is then served
under `<override>/<service>`, so one fake server answers for all of them. Like `AWS_ENDPOINT_URL`,
an override is a startup error when `DEPLOY_ENV=production` (shared/mode.py).
"""
import json
import os
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

PROVIDERS_DIR = Path(__file__).resolve().parent
ENV_PREFIX = "CLOUD_API_ENDPOINT_URL_"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class EndpointError(Exception):
    pass


@cache
def _table(provider_id: str) -> dict:
    path = PROVIDERS_DIR / provider_id / "endpoints.json"
    if not path.is_file():
        return {}
    return {k: v for k, v in json.loads(path.read_text()).items() if not k.startswith("_")}


def override(provider_id: str) -> str | None:
    value = os.environ.get(f"{ENV_PREFIX}{provider_id.upper()}", "").strip().rstrip("/")
    if not value:
        return None
    parts = urlsplit(value)
    loopback = parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS
    if not (loopback or parts.scheme == "https") or parts.username or parts.password or not parts.hostname:
        raise EndpointError(f"{ENV_PREFIX}{provider_id.upper()} must be a loopback http:// or an https:// URL")
    return value


def overridden_providers() -> list:
    return sorted(key[len(ENV_PREFIX):].lower() for key in os.environ if key.startswith(ENV_PREFIX) and os.environ[key].strip())


def api(provider_id: str, service: str, version: str) -> str:
    """`url(...)` plus the API version path, e.g. https://compute.googleapis.com/compute/v1."""
    return f"{url(provider_id, service)}/{version}"


def url(provider_id: str, service: str, **params) -> str:
    """The base URL for one service of a provider (no trailing slash). `params` fill placeholders such
    as `{region}` in regional hosts; an override ignores them (one local server serves every region)."""
    table = _table(provider_id)
    if service not in table:
        raise EndpointError(f"{provider_id} has no endpoint named {service!r}")
    base = override(provider_id)
    if base is not None:
        return f"{base}/{service}"
    return table[service].format(**params).rstrip("/")
