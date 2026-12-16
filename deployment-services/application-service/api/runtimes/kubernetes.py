"""Real deploys to a Kubernetes cluster reached through infrastructure-service's broker (GKE, AKS, or a
cluster the customer brings): build through api/builds (Cloud Build / ACR Tasks in the customer's account
for GKE/AKS; a BYO cluster has no in-account builder, so its builds need LEGACY_PLATFORM_BUILDER_ENABLED),
push with the brokered registry credential (registry_login), then the cloud-neutral K8sDeployer. No Launchpad AWS session and no
cloud SDK: everything cluster-specific comes from the target data (cluster_targets.json).
"""
import logging

from shared.errors.deploy_errors import sanitize_deploy_error

from api.common.naming import app_slug, image_ref, image_tag
from api.k8s.deployer import K8sDeployer
from api.models.environment import Environment

logger = logging.getLogger(__name__)


def _image(environment, application, tag: str, digest: str | None) -> str:
    ref = image_ref(environment.ecr_repository_url, application.name, tag)
    return f"{ref.rsplit(':', 1)[0]}@{digest}" if digest else ref


def _environment(application):
    environment = Environment.objects.filter(infrastructure=application.infrastructure).first()
    if environment is None or environment.status != "ACTIVE":
        status = environment.status if environment else "MISSING"
        raise ValueError(f"Infrastructure is not active. Current status: {status}")
    if not environment.cluster_arn:
        raise ValueError("This infrastructure has no Kubernetes cluster yet")
    if not environment.ecr_repository_url:
        raise ValueError(
            "This cluster has no container registry: re-run the onboarding script with LAUNCHPAD_REGISTRY, "
            "LAUNCHPAD_REGISTRY_USERNAME and LAUNCHPAD_REGISTRY_PASSWORD"
        )
    return environment


def _url(application, refs: dict) -> str | None:
    address = refs.get("public_address")
    return f"http://{address}/{app_slug(application.name)}" if address else None


class BrokeredKubernetesRuntime:
    label = "Kubernetes"

    def _apply(self, application, environment, image: str) -> str | None:
        created = []
        deployer = K8sDeployer(None, application, environment)
        try:
            refs = deployer.deploy(image, created)
        except Exception:
            for _, ref in reversed(created):
                try:
                    deployer.delete_object(ref)
                except Exception as cleanup_error:
                    logger.error(f"Failed to clean up {ref.get('kind')} {ref.get('name')}: {cleanup_error}")
            raise
        return _url(application, refs)

    def deploy(self, service, application) -> str | None:
        tag = resolved_sha = image_digest = build_id = build_task_id = None
        try:
            environment = _environment(application)
            tag = image_tag(application)
            service._enforce_build_budgets(application)
            concurrency_key = service._build_concurrency_key(application)
            try:
                handle = service._start_platform_build(application)
                build_id, resolved_sha = handle.build_id, handle.sha
                build_task_id = application.build_task_id
                result = service._wait_for_platform_build(application, handle)
                resolved_sha, image_digest = result.resolved_sha, result.image_digest
            finally:
                service._release_build_concurrency_slot(concurrency_key)
            tag = service._pinned_image_tag(application, resolved_sha)

            application.status = "DEPLOYING"
            application.save(update_fields=["status"])
            service._abort_if_exited(application)
            url = self._apply(application, environment, _image(environment, application, tag, image_digest))

            application.deployment_url = url
            application.status = "ACTIVE"
            application.error_message = None
            application.save(update_fields=["deployment_url", "status", "error_message"])
            service._record_deployment(
                application, image_tag=tag, resolved_sha=resolved_sha, status="SUCCEEDED", triggered_by="DEPLOY",
                image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
            )
            logger.info(f"Application {application.name} deployed to its Kubernetes cluster at {url}")
            return url
        except Exception as e:
            logger.exception(f"Deployment failed for application {application.name}")
            application.status = "FAILED"
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=["status", "error_message"])
            if tag:
                service._record_deployment(
                    application, image_tag=tag, resolved_sha=resolved_sha, status="FAILED", triggered_by="DEPLOY",
                    image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
                )
            raise

    def rollback(self, service, application, target) -> str | None:
        environment = _environment(application)
        original = (application.alloted_cpu, application.alloted_memory, application.port)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        application.status = "DEPLOYING"
        application.save(update_fields=["status"])
        try:
            service._abort_if_exited(application)
            url = self._apply(
                application, environment, _image(environment, application, target.image_tag, target.image_digest),
            )
        except Exception:
            application.alloted_cpu, application.alloted_memory, application.port = original
            raise
        application.deployment_url = url
        application.status = "ACTIVE"
        application.error_message = None
        application.save(update_fields=[
            "alloted_cpu", "alloted_memory", "port", "deployment_url", "status", "error_message",
        ])
        return url

