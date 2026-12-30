import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

API_TOKEN_PREFIX = "lpt_"
SCOPE_RANK = {"read": 1, "deploy": 2}
INTROSPECT_PATH = "/api/v1/api-tokens/introspect"
INTROSPECT_TIMEOUT_SECONDS = 3

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_APP = rf"/api/v1/applications/{_UUID}"

# The only routes an API token may reach. Anything else is refused for tokens, so new
# endpoints (delete, nuke, members, billing, cloud actions, token management) stay closed
# until someone adds them here on purpose.
TOKEN_ROUTES = (
    ("GET", "/api/v1/infrastructures/", "read"),
    ("GET", rf"/api/v1/infrastructures/{_UUID}/", "read"),
    ("GET", "/api/v1/applications/", "read"),
    ("GET", rf"{_APP}/", "read"),
    ("GET", rf"{_APP}/deployments/", "read"),
    ("GET", rf"{_APP}/deployments/{_UUID}/preview/", "read"),
    ("GET", rf"{_APP}/deployments/{_UUID}/build-logs/", "read"),
    ("GET", rf"{_APP}/build-logs/current/", "read"),
    ("GET", rf"{_APP}/logs/", "read"),
    ("GET", rf"{_APP}/metrics/", "read"),
    ("GET", rf"{_APP}/fix-proposals/", "read"),
    ("POST", rf"{_APP}/deploy/", "deploy"),
    ("POST", rf"{_APP}/retry/", "deploy"),
    ("POST", rf"{_APP}/sleep/", "deploy"),
    ("POST", rf"{_APP}/wake/", "deploy"),
    ("POST", rf"{_APP}/deployments/{_UUID}/rollback/", "deploy"),
)
_COMPILED = tuple((method, re.compile(pattern), scope) for method, pattern, scope in TOKEN_ROUTES)


class ApiTokenError(Exception):
    def __init__(self, status_code, code, message, retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after = retry_after


def is_api_token(value: str) -> bool:
    return value.startswith(API_TOKEN_PREFIX)


def required_scope(method: str, path: str):
    for allowed_method, pattern, scope in _COMPILED:
        if method == allowed_method and pattern.fullmatch(path):
            return scope
    return None


def scope_allows(held: str, required: str) -> bool:
    return SCOPE_RANK.get(held, 0) >= SCOPE_RANK[required]


def client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or ""
    return forwarded.split(",")[0].strip()


def _error_from(response) -> ApiTokenError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code == 404:
        return ApiTokenError(401, "token_invalid", "Invalid API token")
    if response.status_code in (401, 403, 429):
        return ApiTokenError(
            response.status_code,
            body.get("code") or "token_invalid",
            body.get("message") or "Invalid API token",
            response.headers.get("Retry-After"),
        )
    return ApiTokenError(503, "auth_unavailable", "Token verification is unavailable")


def introspect(token: str, scope: str, method: str, path: str, ip: str) -> dict:
    base = getattr(settings, "AUTH_SERVICE_URL", "").rstrip("/")
    try:
        response = requests.post(
            f"{base}{INTROSPECT_PATH}",
            json={"token": token, "required_scope": scope, "method": method, "path": path, "client_ip": ip},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
            timeout=INTROSPECT_TIMEOUT_SECONDS,
        )
    except requests.RequestException:
        logger.warning("api token introspection unreachable")
        raise ApiTokenError(503, "auth_unavailable", "Token verification is unavailable") from None
    if response.status_code == 200:
        return response.json()["claims"]
    raise _error_from(response)
