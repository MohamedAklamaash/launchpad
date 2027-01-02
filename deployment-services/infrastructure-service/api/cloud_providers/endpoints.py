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
    return f"{url(provider_id, service)}/{version}"


def url(provider_id: str, service: str, **params) -> str:
    table = _table(provider_id)
    if service not in table:
        raise EndpointError(f"{provider_id} has no endpoint named {service!r}")
    base = override(provider_id)
    if base is not None:
        return f"{base}/{service}"
    return table[service].format(**params).rstrip("/")
