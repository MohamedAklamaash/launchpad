import logging

from aws.ecr import ECRClient

from api.common.naming import app_slug as _slug
from api.models import Application, Environment

logger = logging.getLogger("api.services.application_deployment_service")



class DeploymentRecordsMixin:
    def _pinned_image_tag(self, application: Application, resolved_sha: str | None) -> str:
        slug = _slug(application.name)
        return f"{slug}-{resolved_sha}" if resolved_sha else f"{slug}-latest"

    def _record_deployment(self, application: Application, image_tag: str, resolved_sha: str | None,
                           status: str, triggered_by: str, tag_source: str | None = None,
                           rolled_back_from=None, image_digest: str | None = None,
                           session=None, environment: Environment | None = None,
                           build_id: str | None = None, build_task_id: str | None = None):
        from api.models.deployment import Deployment
        from api.services.deployment_snapshot import snapshot_env

        try:
            if image_digest is None and session is not None and environment is not None:
                ecr = ECRClient(session)
                repo_name = ECRClient.repository_name_from_url(environment.ecr_repository_url)
                image_digest = ecr.get_image_digest(repo_name, image_tag)

            keys, values_hash = snapshot_env(application.id, application.envs or {})
            Deployment.objects.create(
                application=application,
                image_tag=image_tag,
                image_digest=image_digest,
                commit_sha=resolved_sha,
                tag_source=tag_source or (Deployment.TAG_SOURCE_RESOLVED_SHA if resolved_sha else Deployment.TAG_SOURCE_LATEST),
                compute_type=application.infrastructure.compute_type,
                env_keys=keys,
                env_values_hash=values_hash,
                attached_database_ids=application.attached_database_ids or [],
                cpu=application.alloted_cpu,
                memory=application.alloted_memory,
                port=application.port,
                status=status,
                triggered_by=triggered_by,
                rolled_back_from=rolled_back_from,
                build_id=build_id,
                build_task_id=build_task_id,
            )
        except Exception:
            logger.exception(
                f"Failed to record deployment history for application {application.name} "
                "— the deploy itself is unaffected"
            )

    def _latest_succeeded_deployment(self, application: Application):
        from api.models.deployment import Deployment
        return Deployment.objects.filter(
            application=application, status=Deployment.STATUS_SUCCEEDED, tag_source=Deployment.TAG_SOURCE_RESOLVED_SHA,
        ).order_by('-created_at').first()

    def _has_succeeded_before(self, application: Application) -> bool:
        if application.deployment_url or application.task_definition_arn or application.service_arn:
            return True
        from api.models.deployment import Deployment
        return Deployment.objects.filter(application=application, status=Deployment.STATUS_SUCCEEDED).exists()
