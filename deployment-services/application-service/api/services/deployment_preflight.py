import logging

from aws.session import create_boto3_session

from api.models import Application, Environment
from api.services.deployment_eks import _is_eks

logger = logging.getLogger("api.services.application_deployment_service")


ECS_REQUIRED_ENVIRONMENT_FIELDS = (
    'vpc_id', 'cluster_arn', 'alb_arn', 'alb_dns', 'ecr_repository_url', 'ecs_task_execution_role_arn',
)

EKS_REQUIRED_ENVIRONMENT_FIELDS = ('vpc_id', 'cluster_arn', 'ecr_repository_url', 'alb_dns')


class DeploymentPreflightMixin:
    def _validate_infrastructure(self, application: Application):
        environment = Environment.objects.filter(
            infrastructure=application.infrastructure
        ).first()
        
        if not environment:
            raise ValueError("Infrastructure environment not found")
        
        if environment.status != 'ACTIVE':
            raise ValueError(f"Infrastructure is not active. Current status: {environment.status}")
        
        required = EKS_REQUIRED_ENVIRONMENT_FIELDS if _is_eks(application) else ECS_REQUIRED_ENVIRONMENT_FIELDS
        missing_fields = [field for field in required if not getattr(environment, field)]
        if missing_fields:
            raise ValueError(f"Environment is missing required fields: {', '.join(missing_fields)}")
        
        return environment

    def _abort_if_exited(self, application: Application) -> None:
        from api.models.infrastructure import Infrastructure
        from api.services.exit_enforcement import InfrastructureExitedError

        exited_at = Infrastructure.objects.filter(
            id=application.infrastructure_id
        ).values_list('exited_at', flat=True).first()
        if exited_at is not None:
            raise InfrastructureExitedError(
                "Infrastructure exited during deployment — aborting before applying further changes."
            )

    def _create_aws_session(self, infrastructure):
        if not infrastructure.code:
            raise ValueError("Infrastructure AWS Account ID (code) is not set")

        if not infrastructure.is_cloud_authenticated:
            raise ValueError("Infrastructure is not authenticated with AWS. Please re-authenticate.")

        from aws.session import _refresh_credentials
        try:
            _refresh_credentials(infrastructure)
            infrastructure.refresh_from_db()
        except Exception as e:
            logger.warning(f"Credential refresh failed, proceeding with cached credentials: {e}")

        return create_boto3_session(infrastructure)
