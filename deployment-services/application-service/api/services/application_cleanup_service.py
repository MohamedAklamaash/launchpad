import logging

from aws.alb import ALBClient
from aws.session import create_boto3_session

from api.common.naming import ecs_log_group_for
from api.jobs.cleanup import cleanup_job_resources
from api.k8s.deployer import delete_runtime_resources
from api.k8s.targets import needs_platform_session
from api.models import Application, Environment

logger = logging.getLogger(__name__)

ECS_SERVICE_INACTIVE_TIMEOUT_SECONDS = 900

class ApplicationCleanupService:
    def cleanup_application(self, application: Application):
        try:
            environment = Environment.objects.filter(
                infrastructure=application.infrastructure
            ).first()
            
            if not environment:
                logger.warning(f"No environment found for application {application.name}")
                return
            
            infrastructure = application.infrastructure
            session = create_boto3_session(infrastructure) if needs_platform_session(infrastructure) else None

            from api.runtimes.registry import runtime_by_ref

            owner_runtime = runtime_by_ref((application.runtime_refs or {}).get("runtime"))
            if owner_runtime is not None:
                owner_runtime.cleanup(session, application.runtime_refs)
                logger.info(f"Cleaned up {owner_runtime.label} resources for {application.name}")
                return
            if application.runtime_refs:
                delete_runtime_resources(
                    session, application.infrastructure, environment, application.runtime_refs
                )
                logger.info(f"Successfully cleaned up Kubernetes resources for {application.name}")
                return
            if session is None:
                logger.info(f"{application.name} was never deployed to its cluster; nothing to clean up")
                return

            job_refs = (application.job_state or {}).get("refs")
            if job_refs:
                cleanup_job_resources(session, job_refs)

            if application.service_arn:
                self._delete_ecs_service(session, environment.cluster_arn, application.service_arn)
            
            if application.listener_rule_arn:
                self._delete_listener_rule(session, application.listener_rule_arn)

            if application.host_forward_rule_arn:
                self._delete_listener_rule(session, application.host_forward_rule_arn)

            if application.target_group_arn:
                self._delete_target_group(session, application.target_group_arn)
            
            if application.task_definition_arn:
                self._deregister_task_definition(session, application.task_definition_arn)
            
            self._delete_log_group(session, application)
            
            logger.info(f"Successfully cleaned up AWS resources for application {application.name}")
            
        except Exception as e:
            logger.error(f"Failed to cleanup AWS resources for {application.name}: {e!s}")
            raise
    
    def _delete_ecs_service(self, session, cluster_arn, service_arn):
        import time

        ecs_client = session.client('ecs')
        service_name = service_arn.split('/')[-1]

        def _describe():
            resp = ecs_client.describe_services(cluster=cluster_arn, services=[service_name])
            return resp['services'][0] if resp['services'] else None

        def _status():
            service = _describe()
            return service['status'] if service else None

        try:
            service = _describe()
            status = service['status'] if service else None
            if status in (None, 'INACTIVE'):
                logger.info(f"ECS service {service_name} already gone")
                return
            if status == 'ACTIVE':
                self._skip_connection_draining(session, service)
                try:
                    ecs_client.update_service(cluster=cluster_arn, service=service_name, desiredCount=0)
                    logger.info(f"Scaled service {service_name} to 0 tasks")
                    ecs_client.delete_service(cluster=cluster_arn, service=service_name, force=True)
                    logger.info(f"Deleted ECS service {service_name}")
                except ecs_client.exceptions.ServiceNotActiveException:
                    pass
                except ecs_client.exceptions.ServiceNotFoundException:
                    return

            deadline = time.monotonic() + ECS_SERVICE_INACTIVE_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                status = _status()
                if status in (None, 'INACTIVE'):
                    return
                time.sleep(10)
            raise RuntimeError(
                f"ECS service {service_name} in cluster {cluster_arn} did not reach INACTIVE "
                f"after {ECS_SERVICE_INACTIVE_TIMEOUT_SECONDS}s — last status: {status}"
            )
        except Exception as e:
            logger.error(f"Failed to delete ECS service: {e}")
            raise

    def _skip_connection_draining(self, session, service):
        elbv2 = session.client('elbv2')
        for lb in service.get('loadBalancers', []):
            tg_arn = lb.get('targetGroupArn')
            if not tg_arn:
                continue
            try:
                elbv2.modify_target_group_attributes(
                    TargetGroupArn=tg_arn,
                    Attributes=[{'Key': 'deregistration_delay.timeout_seconds', 'Value': '0'}],
                )
            except Exception:
                logger.warning(f"Could not shorten deregistration delay on {tg_arn}", exc_info=True)

    def _delete_listener_rule(self, session, listener_rule_arn):
        try:
            alb = ALBClient(session)
            alb.client.delete_rule(RuleArn=listener_rule_arn)
            logger.info(f"Deleted listener rule {listener_rule_arn}")
        except Exception as e:
            logger.error(f"Failed to delete listener rule: {e}")

    def _delete_target_group(self, session, target_group_arn):
        import time
        alb = ALBClient(session)
        for attempt in range(6):
            try:
                alb.client.delete_target_group(TargetGroupArn=target_group_arn)
                logger.info(f"Deleted target group {target_group_arn}")
                return
            except alb.client.exceptions.ResourceInUseException:
                delay = min(5 * (2 ** attempt), 60)
                logger.warning(f"TG still in use, retrying in {delay}s (attempt {attempt + 1}/6)")
                time.sleep(delay)
            except Exception as e:
                logger.error(f"Failed to delete target group: {e}")
                raise
        raise RuntimeError(f"Target group {target_group_arn} still in use after 6 attempts — cleanup will be retried")
    
    def _deregister_task_definition(self, session, task_definition_arn):
        try:
            ecs_client = session.client('ecs')
            ecs_client.deregister_task_definition(taskDefinition=task_definition_arn)
            logger.info(f"Deregistered task definition {task_definition_arn}")
        except Exception as e:
            logger.error(f"Failed to deregister task definition: {e}")
            return
        try:
            ecs_client.delete_task_definitions(taskDefinitions=[task_definition_arn])
            logger.info(f"Deleted task definition revision {task_definition_arn}")
        except Exception as e:
            logger.warning(f"Failed to delete task definition revision {task_definition_arn}: {e}")
    
    def _delete_log_group(self, session, application):
        """The task's CloudWatch log group (/ecs/<app>-task) is the one thing the deployer creates that
        the Terraform destroy and the tag sweep never see; it outlived every app delete on the real run
        and billed for its storage. Best effort: a failure here never fails the cleanup job."""
        name = ecs_log_group_for(application)
        try:
            session.client('logs').delete_log_group(logGroupName=name)
            logger.info(f"Deleted log group {name}")
        except Exception as e:
            if getattr(e, 'response', {}).get('Error', {}).get('Code') == 'ResourceNotFoundException':
                logger.info(f"Log group {name} was already gone")
                return
            logger.warning(f"Failed to delete log group {name}: {e}")
