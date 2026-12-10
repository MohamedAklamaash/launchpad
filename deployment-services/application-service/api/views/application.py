import hashlib
import hmac
import json
import logging
import re

from django.conf import settings
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from api.fields import EnvsDecryptionError
from api.models.application import Application
from api.repositories.application import ApplicationRepository
from api.services.application_service import ApplicationService
from api.services.application_sleep_service import ApplicationSleepService
from api.services.deployment_queue import DeploymentQueue
from api.services.exit_enforcement import InfrastructureExitedError, require_not_exited
from api.services.org_authz import (
    Capability,
    get_app_with_capability,
    has_app_capability,
    orgs_enabled,
)

logger = logging.getLogger(__name__)


def _org_authorized_app(request, app_id, capability):
    """Flag-on lookup for an app-scoped action: (app, None) when the caller may perform
    `capability`, else (None, the 404/403 response). 404 covers a missing app, another
    org's app and a non-member alike."""
    try:
        return get_app_with_capability(request.user, app_id, capability), None
    except LookupError:
        return None, Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
    except PermissionError:
        return None, Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)


def _visible_envs(request, app):
    """Env values are secrets. Under org roles a viewer sees the application but not them."""
    if orgs_enabled() and not has_app_capability(request.user, app, Capability.ENV_VARS):
        return {}
    return app.envs


# ── Reusable inline serializers for Swagger ──────────────────────────────────

class AppListItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    cpu = serializers.FloatField(help_text="CPU in vCPU")
    memory = serializers.FloatField(help_text="Memory in GB")
    port = serializers.IntegerField()
    status = serializers.CharField(help_text="CREATED | BUILDING | DEPLOYING | ACTIVE | SLEEPING | FAILED")
    is_sleeping = serializers.BooleanField()
    updated_at = serializers.DateTimeField()

class AppDetailSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    infrastructure_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=["CREATED","BUILDING","DEPLOYING","ACTIVE","SLEEPING","FAILED"])
    is_sleeping = serializers.BooleanField()
    auto_deploy_paused = serializers.BooleanField()
    webhook_configured = serializers.BooleanField()
    last_webhook_at = serializers.DateTimeField(allow_null=True)
    last_webhook_result = serializers.CharField(allow_null=True)
    cpu = serializers.FloatField(help_text="CPU in vCPU")
    memory = serializers.FloatField(help_text="Memory in GB")
    storage = serializers.FloatField()
    port = serializers.IntegerField()
    url = serializers.CharField(help_text="GitHub repo URL")
    branch = serializers.CharField()
    dockerfile_path = serializers.CharField()
    envs = serializers.DictField(child=serializers.CharField())
    attached_database_ids = serializers.ListField(child=serializers.UUIDField())
    deployment_url = serializers.CharField(allow_null=True)
    host_url = serializers.CharField(allow_null=True, help_text="F1b: null until TLS/DNS are live and this app has a host-mode route")
    host_url_status = serializers.CharField(allow_null=True, help_text="Why host_url is null, e.g. 'tls_not_issued', 'dns_not_synced'")
    infrastructure_exited = serializers.BooleanField(help_text="H2: true once this app's infrastructure completed the exit flow — deploy/rollback/create/webhook actions are refused")
    build_id = serializers.CharField(allow_null=True)
    error_message = serializers.CharField(allow_null=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

class AppCreateSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Application name")
    infrastructure_id = serializers.UUIDField(help_text="Target infrastructure UUID")
    project_remote_url = serializers.CharField(help_text="GitHub repo URL, e.g. https://github.com/user/repo")
    project_branch = serializers.CharField(help_text="Branch to deploy, e.g. main")
    description = serializers.CharField(required=False)
    project_commit_hash = serializers.CharField(required=False, help_text="Specific commit SHA (optional)")
    dockerfile_path = serializers.CharField(required=False, default="Dockerfile")
    port = serializers.IntegerField(required=False, default=8080)
    alloted_cpu = serializers.FloatField(required=False, default=0.25, help_text="CPU in vCPU (ECS Fargate must be one of: 0.25, 0.5, 1.0, 2.0, 4.0)")
    alloted_memory = serializers.FloatField(required=False, default=0.5, help_text="Memory in GB (ECS Fargate: 0.5-2.0 GB depending on CPU tier)")
    envs = serializers.DictField(child=serializers.CharField(), required=False, help_text='e.g. {"NODE_ENV":"production"}')

class AppCreateResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()

class AppUpdateSerializer(serializers.Serializer):
    description = serializers.CharField(required=False)
    envs = serializers.DictField(child=serializers.CharField(), required=False, help_text='e.g. {"NODE_ENV":"production"}')
    alloted_cpu = serializers.FloatField(required=False, help_text="CPU in vCPU (ECS Fargate must be one of: 0.25, 0.5, 1.0, 2.0, 4.0)")
    alloted_memory = serializers.FloatField(required=False, help_text="Memory in GB (ECS Fargate: 0.5-2.0 GB depending on CPU tier)")
    port = serializers.IntegerField(required=False)
    project_branch = serializers.CharField(required=False)
    dockerfile_path = serializers.CharField(required=False)
    attached_database_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False,
        help_text="Full replacement list. Does not trigger a redeploy — redeploy to apply.",
    )

class AppUpdateResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    envs = serializers.DictField(child=serializers.CharField())
    alloted_cpu = serializers.FloatField(help_text="CPU in vCPU")
    alloted_memory = serializers.FloatField(help_text="Memory in GB")
    port = serializers.IntegerField()
    attached_database_ids = serializers.ListField(child=serializers.UUIDField())
    updated_at = serializers.DateTimeField()

class QueuedResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always 'QUEUED'")

class SleepResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always 'SLEEPING'")

class WakeResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    status = serializers.CharField(help_text="The application's stored status — 'DEPLOYING' until the background wake job confirms it is healthy and flips it to 'ACTIVE'")

class ErrorSerializer(serializers.Serializer):
    error = serializers.CharField()


# ── Views ─────────────────────────────────────────────────────────────────────

class ApplicationListCreateView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.service = ApplicationService()

    @extend_schema(
        summary="List applications for an infrastructure",
        parameters=[
            OpenApiParameter(
                name="infrastructure_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=True,
                description="UUID of the infrastructure whose applications to list",
            )
        ],
        responses={200: AppListItemSerializer(many=True), 400: ErrorSerializer},
    )
    def get(self, request):
        try:
            infra_id = request.query_params.get("infrastructure_id", "")
            if not infra_id:
                raise Exception("infrastructure_id query parameter is required")
            apps = self.service.get_user_applications(request.user.id, infra_id, actor=request.user)
            return Response([{"id": str(a.id), "name": a.name, "cpu": a.alloted_cpu,
                               "memory": a.alloted_memory, "port": a.port, "status": a.status,
                               "is_sleeping": a.is_sleeping,
                               "updated_at": serializers.DateTimeField().to_representation(a.updated_at)}
                              for a in apps])
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(
        summary="Create a new application",
        request=AppCreateSerializer,
        responses={201: AppCreateResponseSerializer, 400: ErrorSerializer, 403: ErrorSerializer, 500: ErrorSerializer},
    )
    def post(self, request):
        try:
            app = self.service.create_application(request.user, request.data)
            return Response({"id": str(app.id), "name": app.name}, status=status.HTTP_201_CREATED)
        except InfrastructureExitedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except PermissionError as e:
            return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            from django.db import IntegrityError
            if isinstance(e, IntegrityError) and 'unique' in str(e).lower():
                return Response({"error": "An application with this name already exists in this infrastructure."}, status=status.HTTP_409_CONFLICT)
            logger.exception("Failed to create application")
            return Response({"error": "Internal server error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ApplicationDetailDeleteView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.service = ApplicationService()

    @extend_schema(
        summary="Get application details",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        responses={200: AppDetailSerializer, 404: ErrorSerializer},
    )
    def get(self, request, pk=None):
        app = self.service.get_application_details(request.user.id, pk, actor=request.user)
        if not app:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)
        from api.common.host_url import app_host_url
        host_url, host_url_status = app_host_url(app)
        return Response({
            "id": str(app.id), "name": app.name, "description": app.description,
            "infrastructure_id": str(app.infrastructure_id),
            "status": app.status, "is_sleeping": app.is_sleeping,
            "auto_deploy_paused": app.auto_deploy_paused,
            "webhook_configured": bool(app.github_webhook_secret),
            "last_webhook_at": app.last_webhook_at.isoformat() if app.last_webhook_at else None,
            "last_webhook_result": app.last_webhook_result,
            "cpu": app.alloted_cpu, "memory": app.alloted_memory, "storage": app.alloted_storage,
            "port": app.port, "url": app.project_remote_url, "branch": app.project_branch,
            "dockerfile_path": app.dockerfile_path, "build_context": app.build_context or "", "envs": _visible_envs(request, app),
            "attached_database_ids": app.attached_database_ids or [],
            "deployment_url": app.deployment_url,
            "host_url": host_url, "host_url_status": host_url_status,
            "infrastructure_exited": app.infrastructure.exited_at is not None,
            "build_id": app.build_id,
            "error_message": app.error_message if app.status not in ('ACTIVE', 'SLEEPING') else None,
            "created_at": app.created_at.isoformat() if app.created_at else None,
            "updated_at": app.updated_at.isoformat() if app.updated_at else None,
        })

    @extend_schema(
        summary="Delete an application",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        responses={204: None, 403: ErrorSerializer, 404: ErrorSerializer, 400: ErrorSerializer},
    )
    def delete(self, request, pk=None):
        from api.services.application_service import DeploymentInProgressError
        try:
            self.service.delete_application(request.user.id, pk, actor=request.user)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except LookupError as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except PermissionError as e:
            return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)
        except DeploymentInProgressError as e:
            return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class ApplicationUpdateView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.service = ApplicationService()

    @extend_schema(
        summary="Update application configuration",
        description="Partial update — only send fields you want to change. Does not trigger redeployment.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        request=AppUpdateSerializer,
        responses={200: AppUpdateResponseSerializer, 400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 500: ErrorSerializer},
    )
    def patch(self, request, pk=None):
        try:
            updated = self.service.update_application(request.user.id, pk, request.data, actor=request.user)
            if not updated:
                return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
            return Response({
                "id": str(updated.id), "name": updated.name, "description": updated.description,
                "envs": updated.envs, "alloted_cpu": updated.alloted_cpu,
                "alloted_memory": updated.alloted_memory, "port": updated.port,
                "attached_database_ids": updated.attached_database_ids or [],
                "updated_at": updated.updated_at.isoformat(),
            })
        except InfrastructureExitedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except PermissionError as e:
            return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)
        except EnvsDecryptionError:
            # H1 security review (REC3): this is a server-side data/key problem, not a
            # bad request — EnvsDecryptionError is a ValueError subclass, so it must be
            # caught here, before the plain ValueError handler below turns it into a 400
            # with the exception text in the response body.
            logger.error("envs decryption failed for application %s", pk)
            return Response({"error": "Internal server error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("Failed to update application")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ApplicationDeployView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.service = ApplicationService()

    @extend_schema(
        summary="Queue application for deployment",
        description="No request body. Pushes the application onto the Redis deployment queue. The worker picks it up and builds on Launchpad's own infrastructure, then deploys to ECS/EKS.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        request=None,
        responses={202: QueuedResponseSerializer, 400: ErrorSerializer, 404: ErrorSerializer, 500: ErrorSerializer},
    )
    def post(self, request, pk=None):
        try:
            if orgs_enabled():
                app, denied = _org_authorized_app(request, pk, Capability.DEPLOY)
                if denied:
                    return denied
                infra = app.infrastructure
            else:
                app = ApplicationRepository().get_by_id(pk)
                if not app:
                    return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
                from api.repositories.infrastructure import InfrastructureRepository
                from api.services.infrastructure_permissions import (
                    InfrastructurePermissions,
                )
                infra = InfrastructureRepository().get_infrastructure(app.infrastructure_id)
                if not infra or not InfrastructurePermissions.can_update_application(infra, request.user.id):
                    return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)
            require_not_exited(infra)
            # A manual deploy is an explicit override of whatever a prior rollback pinned.
            if app.auto_deploy_paused:
                app.auto_deploy_paused = False
                app.save(update_fields=['auto_deploy_paused'])
            DeploymentQueue.enqueue_deployment(pk, str(app.infrastructure_id))
            return Response({"message": "Deployment queued successfully",
                             "application_id": str(pk), "status": "QUEUED"}, status=status.HTTP_202_ACCEPTED)
        except InfrastructureExitedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("Failed to queue deployment")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ApplicationRetryDeployView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.service = ApplicationService()

    @extend_schema(
        summary="Retry a failed deployment",
        description="No request body. Cleans up partial AWS resources, resets status to CREATED, then re-queues for deployment.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        request=None,
        responses={202: QueuedResponseSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer, 500: ErrorSerializer},
    )
    def post(self, request, pk=None):
        try:
            if orgs_enabled():
                app, denied = _org_authorized_app(request, pk, Capability.DEPLOY)
                if denied:
                    return denied
                infra = app.infrastructure
            else:
                app = ApplicationRepository().get_by_id(pk)
                if not app:
                    return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
                from api.repositories.infrastructure import InfrastructureRepository
                from api.services.infrastructure_permissions import (
                    InfrastructurePermissions,
                )
                infra = InfrastructureRepository().get_infrastructure(app.infrastructure_id)
                if not infra or not InfrastructurePermissions.can_update_application(infra, request.user.id):
                    return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)
            require_not_exited(infra)
            if app.status != 'FAILED':
                return Response(
                    {"error": f"Only a failed deployment can be retried (application status is {app.status})"},
                    status=status.HTTP_409_CONFLICT,
                )

            # A manual (re)deploy is an explicit override of whatever a prior rollback pinned.
            if app.auto_deploy_paused:
                app.auto_deploy_paused = False
                app.save(update_fields=['auto_deploy_paused'])

            # Snapshot deployment handles before nulling them out
            service_arn = app.service_arn
            listener_rule_arn = app.listener_rule_arn
            target_group_arn = app.target_group_arn
            task_definition_arn = app.task_definition_arn
            runtime_refs = app.runtime_refs

            # Reset DB state immediately
            app.status = 'CREATED'
            app.error_message = None
            app.service_arn = None
            app.task_definition_arn = None
            app.target_group_arn = None
            app.listener_rule_arn = None
            app.runtime_refs = None
            app.save(update_fields=['status', 'error_message', 'service_arn',
                                    'task_definition_arn', 'target_group_arn', 'listener_rule_arn',
                                    'runtime_refs'])

            # Enqueue cleanup first, then deployment — worker handles sequencing
            if any([service_arn, listener_rule_arn, target_group_arn, task_definition_arn, runtime_refs]):
                DeploymentQueue.enqueue_cleanup(
                    app_id=pk,
                    infrastructure_id=str(app.infrastructure_id),
                    service_arn=service_arn,
                    listener_rule_arn=listener_rule_arn,
                    target_group_arn=target_group_arn,
                    task_definition_arn=task_definition_arn,
                    runtime=(runtime_refs or {}).get('runtime'),
                    refs=runtime_refs,
                )
            DeploymentQueue.enqueue_deployment(pk, str(app.infrastructure_id))
            return Response({"message": "Deployment retry queued successfully",
                             "application_id": str(pk), "status": "QUEUED"}, status=status.HTTP_202_ACCEPTED)
        except InfrastructureExitedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except Exception as e:
            logger.exception("Failed to retry deployment")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ApplicationSleepView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sleep_service = ApplicationSleepService()
        self.app_repo = ApplicationRepository()

    @extend_schema(
        summary="Put application to sleep",
        description="No request body. Scales ECS desired task count to 0. URL stays registered but stops serving traffic.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        request=None,
        responses={200: SleepResponseSerializer, 400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 500: ErrorSerializer},
    )
    def post(self, request, pk=None):
        try:
            if orgs_enabled():
                app, denied = _org_authorized_app(request, pk, Capability.DEPLOY)
                if denied:
                    return denied
            else:
                app = self.app_repo.get_by_id(pk)
                if not app:
                    return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
                if str(app.user_id) != str(request.user.id):
                    return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)
            require_not_exited(app.infrastructure)
            self.sleep_service.sleep_application(app)
            return Response({"message": "Application put to sleep successfully",
                             "application_id": str(pk), "status": "SLEEPING"})
        except InfrastructureExitedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("Failed to sleep application")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ApplicationWakeView(APIView):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sleep_service = ApplicationSleepService()
        self.app_repo = ApplicationRepository()

    @extend_schema(
        summary="Wake application from sleep",
        description="No request body. Restores ECS desired task count and enqueues a background "
                     "job that waits for the service to become healthy before marking it ACTIVE.",
        parameters=[OpenApiParameter("pk", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
        request=None,
        responses={200: WakeResponseSerializer, 400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 500: ErrorSerializer},
    )
    def post(self, request, pk=None):
        try:
            if orgs_enabled():
                app, denied = _org_authorized_app(request, pk, Capability.DEPLOY)
                if denied:
                    return denied
            else:
                app = self.app_repo.get_by_id(pk)
                if not app:
                    return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
                if str(app.user_id) != str(request.user.id):
                    return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)
            require_not_exited(app.infrastructure)
            self.sleep_service.wake_application(app)
            return Response({"message": "Application is starting — this may take a minute",
                             "application_id": str(pk), "status": app.status})
        except InfrastructureExitedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("Failed to wake application")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ── Deployment history / rollback (owner-only) ───────────────────────────────

class DeploymentListItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    image_tag = serializers.CharField()
    commit_sha = serializers.CharField(allow_null=True)
    compute_type = serializers.CharField()
    status = serializers.CharField()
    triggered_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    rollback_addressable = serializers.BooleanField(
        help_text="False for a row tagged 'latest' (predates the per-commit buildspec) — not a valid rollback target",
    )
    has_build_logs = serializers.BooleanField(
        help_text="True if this row's image came from a platform build whose logs can still be tailed",
    )


class RollbackPreviewSerializer(serializers.Serializer):
    deployment_id = serializers.UUIDField()
    image_tag = serializers.CharField()
    commit_sha = serializers.CharField(allow_null=True)
    compute_type = serializers.CharField()
    cpu = serializers.FloatField(help_text="CPU in vCPU")
    memory = serializers.FloatField(help_text="Memory in GB")
    port = serializers.IntegerField()
    deployed_at = serializers.DateTimeField()
    added_keys = serializers.ListField(child=serializers.CharField())
    removed_keys = serializers.ListField(child=serializers.CharField())
    values_changed = serializers.BooleanField(help_text="Derived from a content hash — no env values are ever returned")


class RollbackQueuedSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    deployment_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always 'QUEUED'")


def _rollback_error_response(e: Exception):
    if isinstance(e, LookupError):
        return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    if isinstance(e, PermissionError):
        return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(e, InfrastructureExitedError):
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


# ── GitHub webhook (unauthenticated; HMAC-verified) ──────────────────────────

class WebhookSecretResponseSerializer(serializers.Serializer):
    webhook_url = serializers.CharField()
    secret = serializers.CharField(help_text="Shown only at issue/rotate time; not retrievable later")
    instructions = serializers.CharField()


@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def application_github_webhook(request, app_id: str):
    # GitHub sends X-GitHub-Event and X-Hub-Signature-256: sha256=<hexdigest>.
    # We verify the per-app HMAC before doing anything else — never trust the payload first.
    event_type = request.headers.get('X-GitHub-Event', '')
    signature_header = request.headers.get('X-Hub-Signature-256', '')

    if not signature_header.startswith('sha256='):
        return Response({"error": "Missing or malformed X-Hub-Signature-256"},
                        status=status.HTTP_401_UNAUTHORIZED)

    try:
        app = Application.objects.get(id=app_id)
    except Application.DoesNotExist:
        return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)

    if not app.github_webhook_secret:
        return Response({"error": "Webhook not configured for this application"},
                        status=status.HTTP_403_FORBIDDEN)

    expected_signature = 'sha256=' + hmac.new(
        app.github_webhook_secret.encode('utf-8'),
        request.body,
        hashlib.sha256,
    ).hexdigest()

    # Constant-time compare avoids leaking the secret via timing side channels.
    if not hmac.compare_digest(signature_header, expected_signature):
        logger.warning(f"GitHub webhook signature mismatch for app {app_id}")
        return Response({"error": "Invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)

    response = _handle_verified_delivery(request, app, app_id, event_type)
    _record_webhook_delivery(app_id, response)
    return response


_WEBHOOK_RESULTS = {"accepted": "deployed", "pong": "ping", "ignored": "ignored", "duplicate": "duplicate"}
_NULL_SHA = '0' * 40


def _record_webhook_delivery(app_id, response):
    result = _WEBHOOK_RESULTS.get((response.data or {}).get("status"), "error")
    Application.objects.filter(id=app_id).update(
        last_webhook_at=timezone.now(), last_webhook_result=result,
    )


def _is_branch_deletion(payload: dict) -> bool:
    return payload.get('deleted') is True or payload.get('after') == _NULL_SHA


def _handle_verified_delivery(request, app, app_id: str, event_type: str):
    # GitHub sends a "ping" when the webhook is first configured; ack it without enqueuing.
    if event_type == 'ping':
        return Response({"status": "pong"}, status=status.HTTP_200_OK)
    if event_type != 'push':
        return Response({"status": "ignored", "event": event_type}, status=status.HTTP_200_OK)

    # GitHub's default content type (application/x-www-form-urlencoded) wraps the JSON body in a
    # `payload` form field; application/json sends it directly. Unwrap the form case so the ref
    # check sees the real event instead of silently treating every push as branch-less.
    payload = request.data if isinstance(request.data, dict) else {}
    if 'ref' not in payload and 'payload' in payload:
        try:
            payload = json.loads(payload['payload'])
        except (TypeError, ValueError):
            payload = None
        if not isinstance(payload, dict):
            logger.warning(f"GitHub webhook for app {app_id}: unparseable form payload")
            return Response({"error": "Invalid payload"}, status=status.HTTP_400_BAD_REQUEST)

    # An app with no tracked branch has no deploy target — ignore rather than deploy every branch.
    if not app.project_branch:
        logger.info(f"GitHub webhook for app {app_id}: no tracked branch configured; ignoring push")
        return Response({"status": "ignored", "reason": "no tracked branch configured"},
                        status=status.HTTP_200_OK)

    # Only redeploy when the push targets the branch this app actually tracks.
    pushed_ref = payload.get('ref', '')
    expected_ref = f"refs/heads/{app.project_branch}"
    if pushed_ref != expected_ref:
        logger.info(f"GitHub webhook for app {app_id}: ignoring push to {pushed_ref} (tracks {expected_ref})")
        return Response(
            {"status": "ignored", "reason": f"pushed ref {pushed_ref} != tracked {expected_ref}"},
            status=status.HTTP_200_OK,
        )

    # H2: an exited infrastructure's role may already be gone — ack without deploying,
    # the same shape as the auto_deploy_paused check below, rather than a 4xx/5xx GitHub
    # would treat as a delivery failure and keep retrying.
    if app.infrastructure.exited_at is not None:
        logger.info(f"GitHub webhook for app {app_id}: infrastructure exited; acknowledging without deploying")
        return Response(
            {"status": "ignored", "reason": "infrastructure exited", "application_id": str(app_id)},
            status=status.HTTP_200_OK,
        )

    # Deleting a tracked branch sends a push whose `after` is all zeros; there is nothing
    # to build, and advancing the commit would fail the running app.
    if _is_branch_deletion(payload):
        logger.info(f"GitHub webhook for app {app_id}: tracked branch deleted; ignoring push")
        return Response(
            {"status": "ignored", "reason": "branch deleted", "application_id": str(app_id)},
            status=status.HTTP_200_OK,
        )

    # GitHub redelivers the same push (manual replay, or its own retry on a slow
    # response) with a stable X-GitHub-Delivery GUID. Without dedup each redelivery
    # triggers another full deployment. SETNX keeps the first delivery and drops
    # repeats within the TTL window; a Redis hiccup falls through to enqueue (we'd
    # rather double-deploy than silently drop a real push).
    delivery_id = request.headers.get('X-GitHub-Delivery', '')
    dedup_key = f"gh:webhook:delivery:{app_id}:{delivery_id}" if delivery_id else None
    if dedup_key:
        try:
            first_seen = DeploymentQueue.get_redis().set(dedup_key, "1", nx=True, ex=3600)
            if not first_seen:
                return Response(
                    {"status": "duplicate", "application_id": str(app_id)},
                    status=status.HTTP_200_OK,
                )
        except Exception:
            logger.warning(f"GitHub webhook dedup check failed for app {app_id}; proceeding")

    # Advance the tracked commit to the SHA that was actually pushed. Without this,
    # project_commit_hash keeps whatever was set at app creation forever, so every
    # webhook rebuild checks out the same commit and produces an image tag identical to
    # the last one — which is why the per-commit tag was not addressable and rollback had
    # nothing to roll back to. `update()` rather than save(): `app` was read before the
    # dedup check and must not write back any other field.
    pushed_sha = payload.get('after')
    if isinstance(pushed_sha, str) and re.fullmatch(r'[0-9a-f]{40}', pushed_sha):
        Application.objects.filter(id=app_id).update(project_commit_hash=pushed_sha)
        logger.info(f"GitHub webhook for app {app_id}: advanced commit to {pushed_sha}")
    else:
        # Not fatal — the build falls back to checking out the tracked branch.
        logger.warning(f"GitHub webhook for app {app_id}: no usable 'after' SHA in payload")

    # A rollback pins the app to a known-good deploy; the next push must not silently undo
    # it. The commit pointer above still advances, so a manual deploy (which clears the
    # pin) or the first push after resuming builds the latest commit, not the pre-rollback
    # one. Resuming alone does not deploy anything.
    if app.auto_deploy_paused:
        logger.info(f"GitHub webhook for app {app_id}: auto-deploy paused by a rollback; acknowledging without deploying")
        return Response(
            {"status": "ignored", "reason": "auto-deploy paused", "application_id": str(app_id)},
            status=status.HTTP_200_OK,
        )

    try:
        DeploymentQueue.enqueue_deployment(str(app_id), str(app.infrastructure_id), source="webhook")
    except Exception:
        logger.exception(f"GitHub webhook failed to enqueue deployment for app {app_id}")
        _release_dedup_key(dedup_key, app_id)
        return Response({"error": "Failed to enqueue deployment"},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({"status": "accepted", "application_id": str(app_id)},
                    status=status.HTTP_202_ACCEPTED)


def _release_dedup_key(dedup_key, app_id):
    # Without this GitHub's Redeliver is answered `duplicate` for the rest of the TTL and
    # the push is lost.
    if not dedup_key:
        return
    try:
        DeploymentQueue.get_redis().delete(dedup_key)
    except Exception:
        logger.warning(f"GitHub webhook could not release dedup key for app {app_id}")


@extend_schema(
    summary="Issue or rotate GitHub webhook secret",
    description=(
        "Generates a fresh per-app HMAC secret for verifying GitHub push webhooks. "
        "The secret is returned ONCE and is not retrievable afterwards — paste it into "
        "GitHub's webhook UI immediately. Calling this again rotates the secret."
    ),
    parameters=[OpenApiParameter("app_id", OpenApiTypes.UUID, OpenApiParameter.PATH, description="Application UUID")],
    request=None,
    responses={200: WebhookSecretResponseSerializer, 403: ErrorSerializer, 404: ErrorSerializer},
)
@api_view(['POST'])
def application_rotate_webhook_secret(request, app_id: str):
    if orgs_enabled():
        app, denied = _org_authorized_app(request, app_id, Capability.DEPLOY)
        if denied:
            return denied
    else:
        app = ApplicationRepository().get_by_id(app_id)
        if not app:
            return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
        if str(app.user_id) != str(request.user.id):
            return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)

    # Gateway is mounted at /api (see gateway-service/main.py), so the public URL we hand
    # to GitHub uses /api/webhooks/... — NOT /api/v1/, which is the internal upstream path.
    public_base = getattr(settings, 'PUBLIC_GATEWAY_URL', '').rstrip('/')
    if not public_base:
        # Without a public base we'd hand GitHub a relative /api/webhooks/... URL that
        # silently never delivers. Fail loudly instead of issuing a dead webhook.
        logger.error("PUBLIC_GATEWAY_URL is not configured; cannot build a webhook URL")
        return Response({"error": "Webhook URL is not configured on the server"},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    secret = app.issue_webhook_secret()
    webhook_url = f"{public_base}/api/webhooks/github/{app_id}"
    return Response({
        "webhook_url": webhook_url,
        "secret": secret,
        "instructions": (
            "In GitHub: Settings > Webhooks > Add webhook. Paste the URL and secret, "
            "set Content type to application/json, and select the 'Just the push event' trigger."
        ),
    }, status=status.HTTP_200_OK)
