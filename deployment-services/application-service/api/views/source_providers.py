"""Repository browsing and token connections for every source provider, behind SOURCE_PROVIDERS_ENABLED
(GitHub's own routes in github_repos.py stay as they were)."""

import logging
import re

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from api.models.user import User
from api.sources import credentials
from api.sources.port import SourceFetchError, SourceLookupError
from api.sources.registry import PROVIDERS, enabled_ids, enabled_provider

logger = logging.getLogger(__name__)

__all__ = ["all_source_repositories", "source_connection", "source_connections", "source_repositories", "source_repository_info"]

MAX_TOKEN_LENGTH = 4096
_TOKEN_CHARS = re.compile(r"^[\x21-\x7e]+$")


def _user_row(request):
    try:
        return User.objects.get(id=request.user.id)
    except User.DoesNotExist:
        return None


def _refusal(code: str, message: str, http_status: int) -> Response:
    return Response({"error": message, "code": code}, status=http_status)


def _lookup_error(e: SourceLookupError) -> Response:
    return _refusal(e.code, str(e), e.status)


def _provider_or_404(provider_id: str):
    provider = enabled_provider(provider_id)
    if provider is None:
        return None, _refusal("source_provider_disabled", "This source provider is not available on this Launchpad.", 404)
    return provider, None


@extend_schema(
    summary="List the repositories the signed-in user can read on a source provider",
    parameters=[
        OpenApiParameter(name="q", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=False),
        OpenApiParameter(name="base_url", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=False),
    ],
)
@api_view(["GET"])
def source_repositories(request, provider: str):
    impl, denied = _provider_or_404(provider)
    if denied:
        return denied
    user = _user_row(request)
    if user is None:
        return _refusal("source_not_connected", "Account not found.", status.HTTP_409_CONFLICT)
    try:
        repos = impl.list_repositories(user, request.query_params.get("q", ""), request.query_params.get("base_url") or None)
    except SourceLookupError as e:
        return _lookup_error(e)
    return Response({"repositories": repos})


def _tagged(impl, repos: list[dict]) -> list[dict]:
    return [{**r, "source": impl.id, "source_label": impl.label} for r in repos]


def _source_error(impl, base_url, code: str, message: str) -> dict:
    return {"source": impl.id, "source_label": impl.label, "base_url": base_url, "code": code, "error": message}


def _list_one(impl, user, query: str, base_url):
    try:
        return _tagged(impl, impl.list_repositories(user, query, base_url)), None
    except SourceLookupError as e:
        return [], _source_error(impl, base_url, e.code, str(e))
    except Exception:
        logger.exception("Listing repositories on %s failed", impl.id)
        return [], _source_error(impl, base_url, "source_error", f"Could not list your {impl.label} repositories.")


@extend_schema(
    summary="Repositories from every connected source in one list; a failing source becomes an error row",
    parameters=[OpenApiParameter(name="q", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=False)],
)
@api_view(["GET"])
def all_source_repositories(request):
    user = _user_row(request)
    query = request.query_params.get("q", "")
    repositories, errors, hosts = [], [], 0
    for provider_id in enabled_ids() if user else ():
        impl = PROVIDERS[provider_id]
        for base_url in impl.listing_hosts(user):
            hosts += 1
            found, error = _list_one(impl, user, query, base_url)
            repositories += found
            errors += [error] if error else []
    repositories.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
    return Response({"repositories": repositories, "errors": errors, "sources": hosts})


@extend_schema(
    summary="Inspect a repository before deploying it: default branch, Dockerfiles, exposed port",
    parameters=[
        OpenApiParameter(name="url", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=True),
        OpenApiParameter(name="branch", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=False),
    ],
)
@api_view(["GET"])
def source_repository_info(request, provider: str):
    impl, denied = _provider_or_404(provider)
    if denied:
        return denied
    url = (request.query_params.get("url") or "").strip()
    if not url:
        return Response({"error": "url query parameter is required"}, status=status.HTTP_400_BAD_REQUEST)
    user = _user_row(request)
    try:
        info = impl.inspect_repository(user, url, request.query_params.get("branch"))
    except SourceFetchError as e:
        return _refusal("invalid_repository_url", str(e), status.HTTP_400_BAD_REQUEST)
    except SourceLookupError as e:
        return _lookup_error(e)
    return Response(info)


@extend_schema(summary="The source providers the signed-in user has connected (GitHub by sign-in or link, the rest by token)")
@api_view(["GET"])
def source_connections(request):
    user = _user_row(request)
    rows = [
        {**row, "applications": PROVIDERS[provider_id].dependent_applications(user, row["base_url"])}
        for provider_id in enabled_ids() for row in PROVIDERS[provider_id].connections(user)
    ] if user else []
    return Response({"connections": rows})


@extend_schema(summary="Connect (PUT) or disconnect (DELETE) a source provider with a pasted access token")
@api_view(["PUT", "DELETE"])
def source_connection(request, provider: str):
    impl, denied = _provider_or_404(provider)
    if denied:
        return denied
    user = _user_row(request)
    if user is None:
        return _refusal("source_not_connected", "Account not found.", status.HTTP_409_CONFLICT)
    if request.method == "DELETE":
        return _disconnect(request, impl, user)
    return _connect(request, impl, user)


def _disconnect(request, impl, user) -> Response:
    base_url = request.query_params.get("base_url") or ""
    try:
        base_url, _ = impl.normalize_connection(base_url, "x", None)
    except SourceLookupError as e:
        return _lookup_error(e)
    credentials.delete(user, impl.id, base_url)
    return Response(status=status.HTTP_204_NO_CONTENT)


def _connect(request, impl, user) -> Response:
    data = request.data if isinstance(request.data, dict) else {}
    token = data.get("token")
    if not isinstance(token, str) or not token.strip():
        return _refusal("invalid_token", "Paste an access token.", status.HTTP_400_BAD_REQUEST)
    token = token.strip()
    if len(token) > MAX_TOKEN_LENGTH or not _TOKEN_CHARS.match(token):
        return _refusal("invalid_token", "That does not look like an access token.", status.HTTP_400_BAD_REQUEST)
    username = data.get("username")
    try:
        base_url, secret = impl.normalize_connection(
            data.get("base_url") if isinstance(data.get("base_url"), str) else None,
            token, username if isinstance(username, str) else None,
        )
        label = impl.validate_connection(secret, base_url)
    except SourceLookupError as e:
        return _lookup_error(e)
    saved = credentials.save(user, impl.id, base_url, secret, label)
    return Response({"provider": impl.id, "base_url": saved.base_url, "account_label": saved.account_label})
