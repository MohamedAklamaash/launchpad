"""The signed-in user's GitHub repositories, for the new-application wizard's repository picker."""

import logging

from aws.github_source import SourceFetchError, get_github_token_for_user
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from api.models.user import User
from api.services.github_repos import (
    GithubLookupError,
    inspect_repository,
    list_repositories,
)

logger = logging.getLogger(__name__)

__all__ = ["github_repositories", "github_repository_info"]


def _user_row(request):
    try:
        return User.objects.get(id=request.user.id)
    except User.DoesNotExist:
        return None


def _lookup_error(e: GithubLookupError) -> Response:
    return Response({"error": str(e), "code": e.code}, status=e.status)


@extend_schema(
    summary="List the signed-in user's GitHub repositories",
    parameters=[OpenApiParameter(name="q", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=False,
                                 description="Filter by name or description (case-insensitive substring)")],
)
@api_view(["GET"])
def github_repositories(request):
    user = _user_row(request)
    token = get_github_token_for_user(user) if user else None
    try:
        repos = list_repositories(user, token, request.query_params.get("q", ""))
    except GithubLookupError as e:
        return _lookup_error(e)
    return Response({"repositories": repos})


@extend_schema(
    summary="Inspect a GitHub repository before deploying it: default branch, Dockerfiles, exposed port",
    parameters=[
        OpenApiParameter(name="url", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=True),
        OpenApiParameter(name="branch", type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=False),
    ],
)
@api_view(["GET"])
def github_repository_info(request):
    url = (request.query_params.get("url") or "").strip()
    if not url:
        return Response({"error": "url query parameter is required"}, status=status.HTTP_400_BAD_REQUEST)
    user = _user_row(request)
    token = get_github_token_for_user(user) if user else None
    try:
        info = inspect_repository(token, url, request.query_params.get("branch"))
    except SourceFetchError as e:
        return Response({"error": str(e), "code": "invalid_repository_url"}, status=status.HTTP_400_BAD_REQUEST)
    except GithubLookupError as e:
        return _lookup_error(e)
    return Response(info)
