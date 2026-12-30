import hashlib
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
from shared.errors.exception import HttpError
from shared.errors.failure_hints import explain_failure, explain_failure_or_generic
from shared.kill_switch import PlatformPaused
from shared.ratelimit.quota import QuotaExceeded

from api.fields import EnvsDecryptionError
from api.jobs.presentation import job_fields
from api.models.application import Application
from api.models.deployment import Deployment
from api.repositories.application import ApplicationRepository
from api.services.app_health import health_fields
from api.services.application_service import ApplicationService
from api.services.application_sleep_service import ApplicationSleepService
from api.services.deploy_quota import charge_deploy_quota, quota_exceeded_response
from api.services.deployment_queue import DeploymentQueue
from api.services.exit_enforcement import (
    InfrastructureBlockedError,
    require_accepts_changes,
)
from api.services.org_authz import (
    Capability,
    get_app_with_capability,
    has_app_capability,
    orgs_enabled,
)
from api.services.pr_preview_view import preview_detail, preview_settings
from api.services.source_webhook_registration import (
    replace_registered_webhook,
    webhook_url,
)
from api.sources.port import InvalidWebhookPayload
from api.sources.registry import provider_by_id, provider_for_application
from api.views.application_rollback import (
    ApplicationDeploymentsView,
    ApplicationResumeAutoDeployView,
    ApplicationRollbackPreviewView,
    ApplicationRollbackView,
)
from api.views.application_serializers import (
    AppCreateResponseSerializer,
    AppCreateSerializer,
    AppDetailSerializer,
    AppListItemSerializer,
    AppUpdateResponseSerializer,
    AppUpdateSerializer,
    ErrorSerializer,
    QueuedResponseSerializer,
    SleepResponseSerializer,
    WakeResponseSerializer,
    WebhookSecretResponseSerializer,
)
from api.views.pr_preview_webhook import handle_pull_request_delivery

__all__ = [
    "ApplicationDeployView",
    "ApplicationDeploymentsView",
    "ApplicationDetailDeleteView",
    "ApplicationListCreateView",
    "ApplicationResumeAutoDeployView",
    "ApplicationRetryDeployView",
    "ApplicationRollbackPreviewView",
    "ApplicationRollbackView",
    "ApplicationSleepView",
    "ApplicationUpdateView",
    "ApplicationWakeView",
    "application_github_webhook",
    "application_rotate_webhook_secret",
    "application_source_webhook",
]

logger = logging.getLogger(__name__)


def _org_authorized_app(request, app_id, capability):
    try:
        return get_app_with_capability(request.user, app_id, capability), None
    except LookupError:
        return None, Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
    except PermissionError:
        return None, Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)


def _visible_envs(request, app):
    if getattr(request, "api_token", None):
        return {key: "[hidden]" for key in (app.envs or {})}
    if orgs_enabled() and not has_app_capability(request.user, app, Capability.ENV_VARS):
        return {}
    return app.envs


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
                               "kind": a.kind,
                               "is_sleeping": a.is_sleeping, **health_fields(a),
                               "alerts_enabled": a.alerts_enabled,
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
        except InfrastructureBlockedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except (QuotaExceeded, PlatformPaused) as e:
            return quota_exceeded_response(e)
        except HttpError as e:
            return Response({"error": e.message}, status=e.status_code)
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
        shown_error = app.error_message if app.status not in ('ACTIVE', 'SLEEPING') else None
        return Response({
            "id": str(app.id), "name": app.name, "description": app.description,
            "infrastructure_id": str(app.infrastructure_id),
            "status": app.status, "is_sleeping": app.is_sleeping, **health_fields(app),
            **job_fields(app),
            "alerts_enabled": app.alerts_enabled,
            "auto_deploy_paused": app.auto_deploy_paused,
            "webhook_configured": bool(app.github_webhook_secret),
            "source_provider": app.source_provider,
            "last_webhook_at": app.last_webhook_at.isoformat() if app.last_webhook_at else None,
            "last_webhook_result": app.last_webhook_result,
            "cpu": app.alloted_cpu, "memory": app.alloted_memory, "storage": app.alloted_storage,
            "machine_size": app.machine_size,
            "port": app.port, "url": app.project_remote_url, "branch": app.project_branch,
            "dockerfile_path": app.dockerfile_path, "build_strategy": app.build_strategy, "build_context": app.build_context or "",
            "install_command": app.install_command or "", "build_command": app.build_command or "", "envs": _visible_envs(request, app),
            "attached_database_ids": app.attached_database_ids or [],
            **preview_detail(app),
            "deployment_url": app.deployment_url,
            "host_url": host_url, "host_url_status": host_url_status,
            "infrastructure_exited": app.infrastructure.exited_at is not None,
            "build_id": app.build_id,
            "error_message": shown_error,
            "failure_hint": explain_failure_or_generic(
                shown_error, app.infrastructure.cloud_provider, deployment_id=str(app.build_id or app.id),
            ),
            "webhook_hint": explain_failure(
                "webhook_delivery_error" if app.last_webhook_result == "error" else None, None, "source",
            ),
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
                "alloted_memory": updated.alloted_memory, "machine_size": updated.machine_size, "port": updated.port,
                "attached_database_ids": updated.attached_database_ids or [],
                "alerts_enabled": updated.alerts_enabled,
                "install_command": updated.install_command or "", "build_command": updated.build_command or "",
                "start_command": updated.start_command or "",
                **preview_settings(updated),
                "updated_at": updated.updated_at.isoformat(),
            })
        except InfrastructureBlockedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except PermissionError as e:
            return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)
        except EnvsDecryptionError:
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
        description="No request body. Pushes the application onto the Redis deployment queue. The worker picks it up, builds the image in the infrastructure's own cloud account, then deploys it.",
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
            require_accepts_changes(infra)
            charge_deploy_quota(user_id=request.user.id, organization_id=app.organization_id, builds=True)
            if app.auto_deploy_paused:
                app.auto_deploy_paused = False
                app.save(update_fields=['auto_deploy_paused'])
            DeploymentQueue.enqueue_deployment(pk, str(app.infrastructure_id))
            return Response({"message": "Deployment queued successfully",
                             "application_id": str(pk), "status": "QUEUED"}, status=status.HTTP_202_ACCEPTED)
        except InfrastructureBlockedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except (QuotaExceeded, PlatformPaused) as e:
            return quota_exceeded_response(e)
        except HttpError as e:
            return Response({"error": e.message}, status=e.status_code)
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
            require_accepts_changes(infra)
            if app.status != 'FAILED':
                return Response(
                    {"error": f"Only a failed deployment can be retried (application status is {app.status})"},
                    status=status.HTTP_409_CONFLICT,
                )
            charge_deploy_quota(user_id=request.user.id, organization_id=app.organization_id, builds=True)

            if app.auto_deploy_paused:
                app.auto_deploy_paused = False
                app.save(update_fields=['auto_deploy_paused'])

            # An app that has served a successful deployment keeps its live service, rule, target group and
            # task definition: the next deploy updates them in place, exactly as a redeploy does. Only an
            # app that never went live has partial resources from the failed attempt worth removing.
            # (Real run: the cleanup of a previously live service ran after the retried deploy had
            # succeeded and deleted the service that deploy had just updated.)
            was_live = Deployment.objects.filter(application=app, status=Deployment.STATUS_SUCCEEDED).exists()
            if was_live:
                app.status = 'CREATED'
                app.error_message = None
                app.save(update_fields=['status', 'error_message'])
                DeploymentQueue.enqueue_deployment(pk, str(app.infrastructure_id))
                return Response({"message": "Deployment retry queued successfully",
                                 "application_id": str(pk), "status": "QUEUED"}, status=status.HTTP_202_ACCEPTED)

            service_arn = app.service_arn
            listener_rule_arn = app.listener_rule_arn
            target_group_arn = app.target_group_arn
            task_definition_arn = app.task_definition_arn
            runtime_refs = app.runtime_refs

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
        except InfrastructureBlockedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except (QuotaExceeded, PlatformPaused) as e:
            return quota_exceeded_response(e)
        except HttpError as e:
            return Response({"error": e.message}, status=e.status_code)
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
            require_accepts_changes(app.infrastructure)
            self.sleep_service.sleep_application(app)
            return Response({"message": "Application put to sleep successfully",
                             "application_id": str(pk), "status": "SLEEPING"})
        except InfrastructureBlockedError as e:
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
            require_accepts_changes(app.infrastructure)
            if app.is_sleeping:
                charge_deploy_quota(user_id=request.user.id, organization_id=app.organization_id, builds=False)
            self.sleep_service.wake_application(app)
            return Response({"message": "Application is starting — this may take a minute",
                             "application_id": str(pk), "status": app.status})
        except InfrastructureBlockedError as e:
            return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)
        except (QuotaExceeded, PlatformPaused) as e:
            return quota_exceeded_response(e)
        except HttpError as e:
            return Response({"error": e.message}, status=e.status_code)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("Failed to wake application")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def application_github_webhook(request, app_id: str):
    return _deliver_webhook(request, "github", app_id)


@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def application_source_webhook(request, provider: str, app_id: str):
    return _deliver_webhook(request, provider, app_id)


def _deliver_webhook(request, provider_id: str, app_id: str):
    provider = provider_by_id(provider_id)
    app = Application.objects.filter(id=app_id).first()
    if provider is None or app is None or not app.github_webhook_secret or app.source_provider != provider_id:
        logger.warning(f"{provider_id} webhook for app {app_id}: no such app, provider mismatch or no webhook secret")
        return _invalid_webhook_signature()

    if not provider.verify_signature(request.headers, request.body, app.github_webhook_secret):
        logger.warning(f"{provider_id} webhook signature mismatch for app {app_id}")
        return _invalid_webhook_signature()

    response = _handle_verified_delivery(request, provider, app, app_id)
    _record_webhook_delivery(app_id, response)
    return response


def _invalid_webhook_signature():
    return Response({"error": "Invalid signature"}, status=status.HTTP_401_UNAUTHORIZED)


_WEBHOOK_RESULTS = {"accepted": "deployed", "pong": "ping", "ignored": "ignored", "duplicate": "duplicate"}
_PREVIEW_RESULTS = {"accepted": "preview", "removed": "preview_removed"}


def _record_webhook_delivery(app_id, response):
    data = response.data or {}
    result = _WEBHOOK_RESULTS.get(data.get("status"), "error")
    if data.get("preview"):
        result = _PREVIEW_RESULTS.get(data.get("status"), result)
    Application.objects.filter(id=app_id).update(
        last_webhook_at=timezone.now(), last_webhook_result=result,
    )


def _handle_verified_delivery(request, provider, app, app_id: str):
    try:
        delivery = provider.parse_delivery(request.headers, request.data, request.body)
    except InvalidWebhookPayload:
        logger.warning(f"{provider.id} webhook for app {app_id}: unparseable payload")
        return Response({"error": "Invalid payload"}, status=status.HTTP_400_BAD_REQUEST)
    if delivery.kind == 'ping':
        return Response({"status": "pong"}, status=status.HTTP_200_OK)
    if delivery.kind == 'ignored':
        return Response({"status": "ignored", "event": delivery.event}, status=status.HTTP_200_OK)
    if delivery.kind == 'pull_request':
        return handle_pull_request_delivery(provider.complete_pull_request(app, delivery.pull_request), request.body, app)

    if not app.project_branch:
        logger.info(f"{provider.id} webhook for app {app_id}: no tracked branch configured; ignoring push")
        return Response({"status": "ignored", "reason": "no tracked branch configured"},
                        status=status.HTTP_200_OK)

    expected_ref = f"refs/heads/{app.project_branch}"
    push = next((p for p in delivery.pushes if p.ref == expected_ref), None)
    if push is None:
        pushed_ref = delivery.pushes[0].ref if delivery.pushes else ''
        logger.info(f"{provider.id} webhook for app {app_id}: ignoring push to {pushed_ref} (tracks {expected_ref})")
        return Response(
            {"status": "ignored", "reason": f"pushed ref {pushed_ref} != tracked {expected_ref}"},
            status=status.HTTP_200_OK,
        )

    if app.infrastructure.exited_at is not None:
        logger.info(f"{provider.id} webhook for app {app_id}: infrastructure exited; acknowledging without deploying")
        return Response(
            {"status": "ignored", "reason": "infrastructure exited", "application_id": str(app_id)},
            status=status.HTTP_200_OK,
        )

    if push.deleted:
        logger.info(f"{provider.id} webhook for app {app_id}: tracked branch deleted; ignoring push")
        return Response(
            {"status": "ignored", "reason": "branch deleted", "application_id": str(app_id)},
            status=status.HTTP_200_OK,
        )

    dedup_key = f"gh:webhook:body:{app_id}:{hashlib.sha256(request.body).hexdigest()}"
    try:
        first_seen = DeploymentQueue.get_redis().set(dedup_key, "1", nx=True, ex=3600)
        if not first_seen:
            return Response(
                {"status": "duplicate", "application_id": str(app_id)},
                status=status.HTTP_200_OK,
            )
    except Exception:
        logger.warning(f"GitHub webhook dedup check failed for app {app_id}; proceeding")

    pushed_sha = push.sha
    if isinstance(pushed_sha, str) and re.fullmatch(r'[0-9a-f]{40}', pushed_sha):
        Application.objects.filter(id=app_id).update(project_commit_hash=pushed_sha)
        logger.info(f"{provider.id} webhook for app {app_id}: advanced commit to {pushed_sha}")
    else:
        logger.warning(f"{provider.id} webhook for app {app_id}: no usable 'after' SHA in payload")

    if app.auto_deploy_paused:
        logger.info(f"{provider.id} webhook for app {app_id}: auto-deploy paused by a rollback; acknowledging without deploying")
        return Response(
            {"status": "ignored", "reason": "auto-deploy paused", "application_id": str(app_id)},
            status=status.HTTP_200_OK,
        )

    try:
        charge_deploy_quota(user_id=None, organization_id=app.organization_id, builds=True)
    except (QuotaExceeded, PlatformPaused) as e:
        logger.warning(f"{provider.id} webhook for app {app_id}: not deployed, {e}")
        _release_dedup_key(dedup_key, app_id)
        return quota_exceeded_response(e)
    except HttpError:
        logger.warning(f"{provider.id} webhook for app {app_id}: quota limiter unavailable; not deployed")
        _release_dedup_key(dedup_key, app_id)
        return Response({"error": "Rate limiter unavailable"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

    try:
        DeploymentQueue.enqueue_deployment(str(app_id), str(app.infrastructure_id), source="webhook")
    except Exception:
        logger.exception(f"{provider.id} webhook failed to enqueue deployment for app {app_id}")
        _release_dedup_key(dedup_key, app_id)
        return Response({"error": "Failed to enqueue deployment"},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return Response({"status": "accepted", "application_id": str(app_id)},
                    status=status.HTTP_202_ACCEPTED)


def _release_dedup_key(dedup_key, app_id):
    try:
        DeploymentQueue.get_redis().delete(dedup_key)
    except Exception:
        logger.warning(f"GitHub webhook could not release dedup key for app {app_id}")


@extend_schema(
    summary="Issue or rotate the webhook secret",
    description=(
        "Generates a fresh per-app secret for verifying push webhooks from the source provider. "
        "The secret is returned ONCE and is not retrievable afterwards — paste it into "
        "the provider's webhook UI immediately (GitLab and Bitbucket webhooks are registered for you when "
        "the connected token allows it; `registered` says so). Calling this again rotates the secret."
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

    public_base = getattr(settings, 'PUBLIC_GATEWAY_URL', '').rstrip('/')
    if not public_base:
        logger.error("PUBLIC_GATEWAY_URL is not configured; cannot build a webhook URL")
        return Response({"error": "Webhook URL is not configured on the server"},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    secret = app.issue_webhook_secret()
    provider = provider_for_application(app)
    url = webhook_url(public_base, app)
    registered = replace_registered_webhook(app, url, secret)
    return Response({
        "webhook_url": url,
        "secret": secret,
        "provider": app.source_provider,
        "registered": registered,
        "instructions": provider.webhook_instructions(bool(settings.PREVIEW_DEPLOYMENTS_ENABLED)),
    }, status=status.HTTP_200_OK)
