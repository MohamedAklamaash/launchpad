import logging

from aws.session import create_boto3_session

from api.jobs.lifecycle import (
    complete_wake_background,
    sleep_background,
    wake_background,
)
from api.models.application import Application
from api.models.environment import Environment
from api.repositories.infrastructure import InfrastructureRepository
from api.services.exit_enforcement import require_accepts_changes

logger = logging.getLogger(__name__)


class ApplicationSleepService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()

    def _get_environment(self, infra):
        env = Environment.objects.filter(infrastructure=infra).first()
        if not env or not env.cluster_arn:
            raise ValueError("Infrastructure environment not found or cluster_arn missing")
        return env

    def _get_cluster_arn(self, infra):
        return self._get_environment(infra).cluster_arn

    def sleep_application(self, application: Application):
        if application.status != 'ACTIVE':
            raise ValueError(f"Cannot sleep application in {application.status} state")
        
        if application.is_sleeping:
            raise ValueError("Application is already sleeping")

        infra = self.infra_repo.get_infrastructure(application.infrastructure_id)
        if not infra:
            raise ValueError("Infrastructure not found")
        require_accepts_changes(infra)

        if application.kind != 'web':
            sleep_background(application)
            return

        from api.runtimes.registry import real_runtime_for
        runtime = real_runtime_for(infra)
        if runtime is not None:
            runtime.sleep(application)
            return

        if not application.service_arn:
            raise ValueError("Application has no ECS service")

        cluster_arn = self._get_cluster_arn(infra)
        session = create_boto3_session(infra)
        ecs = session.client('ecs')

        try:
            response = ecs.describe_services(
                cluster=cluster_arn,
                services=[application.service_arn]
            )
            
            if not response['services']:
                raise ValueError("ECS service not found")
            
            current_count = response['services'][0]['desiredCount']
            
            ecs.update_service(
                cluster=cluster_arn,
                service=application.service_arn,
                desiredCount=0
            )
            
            application.is_sleeping = True
            application.desired_count = current_count
            application.status = 'SLEEPING'
            application.save(update_fields=['is_sleeping', 'desired_count', 'status'])
            
            logger.info(f"Application {application.name} put to sleep (saved count: {current_count})")
            
        except Exception as e:
            logger.error(f"Failed to sleep application {application.name}: {e}")
            raise
    
    def wake_application(self, application: Application):
        if not application.is_sleeping:
            raise ValueError("Application is not sleeping")

        infra = self.infra_repo.get_infrastructure(application.infrastructure_id)
        if not infra:
            raise ValueError("Infrastructure not found")
        require_accepts_changes(infra)

        if application.kind != 'web':
            wake_background(application)
            return

        from api.runtimes.registry import real_runtime_for
        runtime = real_runtime_for(infra)
        if runtime is not None:
            runtime.wake(application)
            return

        if not application.service_arn:
            raise ValueError("Application has no ECS service")

        cluster_arn = self._get_cluster_arn(infra)
        session = create_boto3_session(infra)
        ecs = session.client('ecs')

        try:
            restore_count = application.desired_count if application.desired_count > 0 else 1

            ecs.update_service(
                cluster=cluster_arn,
                service=application.service_arn,
                desiredCount=restore_count
            )

            application.is_sleeping = False
            application.status = 'DEPLOYING'
            application.desired_count = restore_count
            application.save(update_fields=['is_sleeping', 'status', 'desired_count'])

            logger.info(f"Application {application.name} wake requested (restoring count: {restore_count})")

            from api.services.deployment_queue import DeploymentQueue
            DeploymentQueue.enqueue_wake(application.id, application.infrastructure_id)

        except Exception as e:
            logger.error(f"Failed to wake application {application.name}: {e}")
            raise

    def complete_wake(self, application: Application):
        if application.kind != 'web':
            try:
                complete_wake_background(application)
            except Exception as e:
                from shared.errors.deploy_errors import sanitize_deploy_error

                logger.error(f"Wake did not complete for application {application.name}: {e}")
                application.status = 'FAILED'
                application.error_message = sanitize_deploy_error(e)
                application.save(update_fields=['status', 'error_message'])
            return

        from aws.alb import ALBClient
        from shared.errors.deploy_errors import sanitize_deploy_error

        from api.common.naming import app_slug as _slug
        from api.services.application_deployment_service import (
            ApplicationDeploymentService,
        )

        deploy_service = ApplicationDeploymentService()

        try:
            infra = self.infra_repo.get_infrastructure(application.infrastructure_id)
            if not infra:
                raise ValueError("Infrastructure not found")
            require_accepts_changes(infra)

            from api.runtimes.registry import real_runtime_for
            runtime = real_runtime_for(infra)
            if runtime is not None:
                runtime.complete_wake(application)
                logger.info(f"Application {application.name} woke up and is now ACTIVE")
                return

            environment = self._get_environment(infra)
            session = deploy_service._create_aws_session(infra)

            service_name = f"{_slug(application.name)}-service"
            deploy_service._wait_for_service_stable_with_refresh(
                infra, environment.cluster_arn, service_name,
                expected_task_definition_arn=application.task_definition_arn,
            )

            alb = ALBClient(session)
            deploy_service._wait_for_target_healthy(
                alb, application.target_group_arn, desired_count=application.desired_count,
            )

            deploy_service._abort_if_exited(application)
        except Exception as e:
            logger.error(f"Wake did not complete for application {application.name}: {e}")
            application.status = 'FAILED'
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=['status', 'error_message'])
            return

        application.status = 'ACTIVE'
        application.error_message = None
        application.save(update_fields=['status', 'error_message'])
        logger.info(f"Application {application.name} woke up and is now ACTIVE")
