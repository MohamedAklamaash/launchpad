"""Fix proposals: the files Launchpad would add or change in a repository to make it deployable, and the
pull request that proposes them. Session sign-in only for the write: an API token is refused before the view
runs (shared/auth/api_token.py has no route for it) and again here. Behind FIX_PULL_REQUESTS_ENABLED."""
import logging

from django.conf import settings
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from shared.errors.exception import HttpError
from shared.errors.failure_hints import explain_failure
from shared.ratelimit.quota import QuotaExceeded

from api.fixes.diff import proposal_dict
from api.fixes.service import (
    FixRefused,
    FixTarget,
    list_proposals,
    open_pull_request,
    target_for_application,
    target_for_repository,
)
from api.models.user import User
from api.repositories.application import ApplicationRepository
from api.services.deploy_quota import quota_exceeded_response
from api.services.org_authz import Capability, get_app_with_capability, orgs_enabled
from api.sources.port import SourceFetchError, SourceLookupError
from api.sources.registry import enabled_provider, provider_for_application

logger = logging.getLogger(__name__)

__all__ = ["application_fix_proposals", "application_fix_pull_request", "repository_fix_proposals", "repository_fix_pull_request"]

MAX_FIELD = 255


def _refusal(code: str, message: str, http_status: int, **extra) -> Response:
    hint = explain_failure(code, None, "source")
    return Response({"error": message, "code": code, "failure_hint": hint, **extra}, status=http_status)


def _disabled() -> Response | None:
    if getattr(settings, "FIX_PULL_REQUESTS_ENABLED", False):
        return None
    return _refusal("fix_pull_requests_disabled", "Pull requests with fixes are not available on this Launchpad.", 404)


def _lookup_error(e: SourceLookupError) -> Response:
    extra = {"access": _access(e.access)} if isinstance(e, FixRefused) else {}
    return _refusal(e.code, str(e), e.status, **extra)


def _access(access) -> dict:
    return {"can_write": access.can_write, "identity": access.identity, "reason": access.reason,
            "message": access.message, "reconnect": access.reconnect}


def _user_row(request):
    return User.objects.filter(id=request.user.id).first()


def _authorized_app(request, app_id):
    if orgs_enabled():
        return get_app_with_capability(request.user, app_id, Capability.DEPLOY)
    from api.repositories.infrastructure import InfrastructureRepository
    from api.services.infrastructure_permissions import InfrastructurePermissions

    app = ApplicationRepository().get_by_id(app_id)
    if not app:
        raise LookupError("Application not found")
    infra = InfrastructureRepository().get_infrastructure(app.infrastructure_id)
    if not infra or not InfrastructurePermissions.can_update_application(infra, request.user.id):
        raise PermissionError("Unauthorized")
    return app


def _app_target(request, app_id) -> tuple[FixTarget | None, Response | None]:
    try:
        app = _authorized_app(request, app_id)
    except LookupError:
        return None, Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
    except PermissionError:
        return None, Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)
    user = _user_row(request)
    if user is None:
        return None, _refusal("source_not_connected", "Account not found.", status.HTTP_409_CONFLICT)
    try:
        return target_for_application(provider_for_application(app), user, app), None
    except SourceFetchError as e:
        return None, _refusal("repo_not_found", str(e), status.HTTP_400_BAD_REQUEST)
    except SourceLookupError as e:
        return None, _lookup_error(e)


def _repo_target(request, provider_id: str, source: dict) -> tuple[FixTarget | None, Response | None]:
    provider = enabled_provider(provider_id)
    if provider is None:
        return None, _refusal("source_provider_disabled", "This source provider is not available on this Launchpad.", 404)
    values = {k: str(source.get(k) or "").strip()[:MAX_FIELD] for k in ("url", "branch", "build_context")}
    user = _user_row(request)
    if not values["url"] or user is None:
        return None, _refusal("repo_not_found", "Give the repository URL.", status.HTTP_400_BAD_REQUEST)
    try:
        return target_for_repository(provider, user, values["url"], values["branch"], values["build_context"]), None
    except SourceFetchError as e:
        return None, _refusal("repo_not_found", str(e), status.HTTP_400_BAD_REQUEST)
    except SourceLookupError as e:
        return None, _lookup_error(e)


def _list(target: FixTarget) -> Response:
    try:
        return Response(list_proposals(target))
    except SourceLookupError as e:
        return _lookup_error(e)


def _create(request, target: FixTarget, fix_id: str) -> Response:
    if getattr(request, "api_token", None):
        return _refusal("session_required", "Opening a pull request needs a signed-in session, not an API token.", 403)
    try:
        link, proposal = open_pull_request(target, fix_id)
    except QuotaExceeded as e:
        return quota_exceeded_response(e)
    except HttpError as e:
        return Response({"error": e.message}, status=e.status_code)
    except SourceLookupError as e:
        return _lookup_error(e)
    return Response(
        {"pull_request": {"number": link.number, "url": link.url, "created": link.created}, "fix": proposal_dict(proposal),
         "branch": f"launchpad/fix-{fix_id}", "label": target.provider.label,
         "request_noun": target.provider.change_request_noun},
        status=status.HTTP_201_CREATED if link.created else status.HTTP_200_OK,
    )


@extend_schema(summary="Fixes Launchpad can propose for an application's repository", responses={200: OpenApiTypes.OBJECT})
@api_view(["GET"])
def application_fix_proposals(request, app_id):
    if (denied := _disabled()) is not None:
        return denied
    target, error = _app_target(request, app_id)
    return error or _list(target)


@extend_schema(summary="Open a pull request in the application's repository with one fix", request=None, responses={201: OpenApiTypes.OBJECT})
@api_view(["POST"])
def application_fix_pull_request(request, app_id, fix_id):
    if (denied := _disabled()) is not None:
        return denied
    target, error = _app_target(request, app_id)
    return error or _create(request, target, fix_id)


@extend_schema(
    summary="Fixes Launchpad can propose for a repository that is not an application yet",
    parameters=[OpenApiParameter(name=n, type=OpenApiTypes.STR, location=OpenApiParameter.QUERY, required=n == "url") for n in ("url", "branch", "build_context")],
)
@api_view(["GET"])
def repository_fix_proposals(request, provider):
    if (denied := _disabled()) is not None:
        return denied
    target, error = _repo_target(request, provider, request.query_params)
    return error or _list(target)


@extend_schema(summary="Open a pull request with one fix in a repository that is not an application yet", responses={201: OpenApiTypes.OBJECT})
@api_view(["POST"])
def repository_fix_pull_request(request, provider, fix_id):
    if (denied := _disabled()) is not None:
        return denied
    data = request.data if isinstance(request.data, dict) else {}
    target, error = _repo_target(request, provider, data)
    return error or _create(request, target, fix_id)
