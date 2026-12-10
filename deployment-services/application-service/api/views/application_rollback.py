import logging

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.services.exit_enforcement import InfrastructureBlockedError
from api.views.application_serializers import (
    AppDetailSerializer,
    DeploymentListItemSerializer,
    ErrorSerializer,
    RollbackPreviewSerializer,
    RollbackQueuedSerializer,
)

logger = logging.getLogger("api.views.application")


def _rollback_error_response(e: Exception):
    from shared.errors.exception import HttpError
    from shared.ratelimit.quota import QuotaExceeded

    from api.services.deploy_quota import quota_exceeded_response
    if isinstance(e, QuotaExceeded):
        return quota_exceeded_response(e)
    if isinstance(e, HttpError):
        return Response({"error": e.message}, status=e.status_code)
    if isinstance(e, LookupError):
        return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    if isinstance(e, PermissionError):
        return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(e, InfrastructureBlockedError):
        return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
    from api.services.application_service import DeploymentInProgressError
    if isinstance(e, DeploymentInProgressError):
        return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
    if isinstance(e, ValueError):
        return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    logger.exception("Unhandled rollback view error")
    return Response({"error": "Internal error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ApplicationDeploymentsView(APIView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from api.services.rollback_service import RollbackService
        self.service = RollbackService()

    @extend_schema(
        summary="List deployment history for an application",
        description="Owner only — invited users get 403. Newest first; only successful deploys/rollbacks are addressable.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        responses={200: DeploymentListItemSerializer(many=True), 403: ErrorSerializer, 404: ErrorSerializer},
    )
    def get(self, request, pk=None):
        try:
            deployments = self.service.list_deployments(request.user.id, pk, actor=request.user)
        except Exception as e:
            return _rollback_error_response(e)
        from api.models.deployment import Deployment
        return Response([{
            "id": str(d.id), "image_tag": d.image_tag, "commit_sha": d.commit_sha,
            "compute_type": d.compute_type, "status": d.status, "triggered_by": d.triggered_by,
            "created_at": d.created_at,
            "rollback_addressable": d.tag_source == Deployment.TAG_SOURCE_RESOLVED_SHA,
            "has_build_logs": bool(d.build_id and d.build_task_id),
        } for d in deployments])


class ApplicationRollbackPreviewView(APIView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from api.services.rollback_service import RollbackService
        self.service = RollbackService()

    @extend_schema(
        summary="Preview a rollback's config diff",
        description="Owner only. Key-name changes and a values-changed indicator derived from a content hash — never the values themselves.",
        parameters=[
            OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID"),
            OpenApiParameter("deployment_id", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Deployment UUID to preview rolling back to"),
        ],
        responses={200: RollbackPreviewSerializer, 403: ErrorSerializer, 404: ErrorSerializer},
    )
    def get(self, request, pk=None, deployment_id=None):
        try:
            preview = self.service.get_rollback_preview(request.user.id, pk, deployment_id, actor=request.user)
        except Exception as e:
            return _rollback_error_response(e)
        return Response(preview)


class ApplicationRollbackView(APIView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from api.services.rollback_service import RollbackService
        self.service = RollbackService()

    @extend_schema(
        summary="Roll back to a previous deployment",
        description=(
            "Owner only. No request body. Skips the build — pins to the image already in ECR "
            "and restores the CPU/memory/port that shipped with it. Env values are always "
            "re-read from the application's current config, never from the snapshot. Also "
            "pauses auto-deploy on push until a manual deploy or the resume endpoint clears it."
        ),
        parameters=[
            OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID"),
            OpenApiParameter("deployment_id", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Deployment UUID to roll back to"),
        ],
        request=None,
        responses={202: RollbackQueuedSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer, 400: ErrorSerializer},
    )
    def post(self, request, pk=None, deployment_id=None):
        try:
            target = self.service.trigger_rollback(request.user.id, pk, deployment_id, actor=request.user)
        except Exception as e:
            return _rollback_error_response(e)
        return Response({
            "message": "Rollback queued", "application_id": str(pk),
            "deployment_id": str(target.id), "status": "QUEUED",
        }, status=status.HTTP_202_ACCEPTED)


class ApplicationResumeAutoDeployView(APIView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from api.services.rollback_service import RollbackService
        self.service = RollbackService()

    @extend_schema(
        summary="Resume auto-deploy on push",
        description="Owner only. No request body. Clears the pin a rollback set; the next push deploys. Does not trigger a deploy itself.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        request=None,
        responses={200: AppDetailSerializer, 403: ErrorSerializer, 404: ErrorSerializer},
    )
    def post(self, request, pk=None):
        try:
            self.service.resume_auto_deploy(request.user.id, pk, actor=request.user)
        except Exception as e:
            return _rollback_error_response(e)
        return Response({"message": "Auto-deploy resumed", "application_id": str(pk)})
