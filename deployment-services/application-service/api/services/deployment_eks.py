import logging

from aws.ecr import ECRClient
from shared.enums.orchestrator import ComputeType

from api.k8s.deployer import EKSDeployer
from api.models import Application, Environment

logger = logging.getLogger("api.services.application_deployment_service")


def _is_eks(application: Application) -> bool:
    return application.infrastructure.compute_type == ComputeType.EKS


class EksDeploymentMixin:
    def _deploy_to_eks(self, session, application: Application, environment: Environment,
                       image_tag: str, created_resources: list, resolved_sha: str | None = None,
                       image_digest: str | None = None, build_id: str | None = None,
                       build_task_id: str | None = None):
        ecr = ECRClient(session)
        image_uri = ecr.get_image_ref(environment.ecr_repository_url, image_tag, image_digest)

        application.status = 'DEPLOYING'
        application.save(update_fields=['status'])

        self._abort_if_exited(application)
        EKSDeployer(session, application, environment).deploy(image_uri, created_resources)

        deployment_url = self._generate_deployment_url(application, environment)
        application.deployment_url = deployment_url
        application.status = 'ACTIVE'
        application.error_message = None
        application.save(update_fields=['deployment_url', 'status', 'error_message'])

        self._record_deployment(
            application, image_tag=image_tag, resolved_sha=resolved_sha,
            status='SUCCEEDED', triggered_by='DEPLOY',
            session=session, environment=environment,
            image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
        )
        logger.info(f"Application {application.name} deployed to EKS at {deployment_url}")
        return deployment_url

    def _rollback_eks(self, session, application: Application, environment: Environment, target, created_resources: list) -> str:
        ecr = ECRClient(session)
        image_uri = ecr.get_image_ref(environment.ecr_repository_url, target.image_tag, target.image_digest)

        original = (application.alloted_cpu, application.alloted_memory, application.port)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        try:
            self._abort_if_exited(application)
            EKSDeployer(session, application, environment).deploy(image_uri, created_resources)
        except Exception:
            application.alloted_cpu, application.alloted_memory, application.port = original
            raise

        deployment_url = self._generate_deployment_url(application, environment)
        application.deployment_url = deployment_url
        application.status = 'ACTIVE'
        application.error_message = None
        application.save(update_fields=[
            'alloted_cpu', 'alloted_memory', 'port', 'deployment_url', 'status', 'error_message',
        ])
        return deployment_url
