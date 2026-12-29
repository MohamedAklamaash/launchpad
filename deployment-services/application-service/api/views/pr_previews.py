import logging

from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from api.models.pr_preview import PullRequestPreview
from api.repositories.application import ApplicationRepository
from api.repositories.infrastructure import InfrastructureRepository
from api.services.application_service import (
    ApplicationService,
    DeploymentInProgressError,
)
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import Capability, orgs_enabled
from api.services.pr_preview_view import serialize_preview
from api.views.application import _org_authorized_app

logger = logging.getLogger(__name__)

__all__ = ["pr_preview_delete", "pr_preview_list"]


def _parent_for(request, app_id, capability):
    if orgs_enabled():
        return _org_authorized_app(request, app_id, capability)
    app = ApplicationRepository().get_by_id(app_id, defer_envs=True)
    if app is None:
        return None, Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
    infra = InfrastructureRepository().get_infrastructure(app.infrastructure_id)
    if capability is Capability.VIEW:
        allowed = infra is not None and InfrastructurePermissions.can_view_application(infra, request.user.id)
    else:
        allowed = infra is not None and InfrastructurePermissions.can_update_application(infra, request.user.id)
    if not allowed:
        return None, Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
    return app, None


@api_view(["GET"])
def pr_preview_list(request, app_id):
    parent, denied = _parent_for(request, app_id, Capability.VIEW)
    if denied:
        return denied
    previews = (
        PullRequestPreview.objects.filter(parent=parent).select_related("application", "application__infrastructure")
        .order_by("-pr_number")
    )
    return Response([serialize_preview(p) for p in previews])


@api_view(["DELETE"])
def pr_preview_delete(request, app_id, preview_id):
    parent, denied = _parent_for(request, app_id, Capability.DEPLOY)
    if denied:
        return denied
    preview = PullRequestPreview.objects.select_related("application").filter(
        parent=parent, application_id=preview_id,
    ).first()
    if preview is None:
        return Response({"error": "Preview not found"}, status=status.HTTP_404_NOT_FOUND)
    try:
        ApplicationService().teardown_application(preview.application)
    except DeploymentInProgressError as e:
        return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
    return Response(status=status.HTTP_204_NO_CONTENT)
