import logging
import re
import time

from aws import platform_builder
from aws.alb import ALBClient
from aws.container_config import HOST_MODE_HEALTH_CHECK_PATH
from aws.ecr import ECRClient
from aws.ecs import ECSClient
from aws.github_source import resolve_commit_sha
from aws.session import create_boto3_session
from aws.tags import app_tags
from aws.tags import target_group_tags as _target_group_tags
from botocore.exceptions import ClientError
from shared.aws.app_security_group import (
    app_security_group_name,
)
from shared.aws.app_security_group import (
    get_or_create_app_security_group as _shared_get_or_create_app_sg,
)
from shared.enums.orchestrator import ComputeType
from shared.errors.deploy_errors import sanitize_deploy_error

from api.common.host_url import (
    HostUrlNotAvailable,
    build_app_hostname,
    infra_host_ready,
)
from api.common.naming import app_slug as _slug
from api.common.naming import ecs_log_group as _legacy_ecs_log_group
from api.common.naming import ecs_task_family as _legacy_ecs_task_family
from api.common.naming import ecs_task_family_for as _ecs_task_family_for
from api.common.naming import image_tag as _image_tag
from api.common.naming import new_ecs_log_group as _new_ecs_log_group
from api.common.naming import new_ecs_task_family as _new_ecs_task_family
from api.common.naming import target_group_name as _target_group_name
from api.k8s.deployer import EKSDeployer
from api.models import Application, Environment
from api.repositories.infrastructure import InfrastructureRepository

logger = logging.getLogger(__name__)

ECS_REQUIRED_ENVIRONMENT_FIELDS = (
    'vpc_id', 'cluster_arn', 'alb_arn', 'alb_dns', 'ecr_repository_url', 'ecs_task_execution_role_arn',
)
EKS_REQUIRED_ENVIRONMENT_FIELDS = ('vpc_id', 'cluster_arn', 'ecr_repository_url', 'alb_dns')


def _is_eks(application: Application) -> bool:
    return application.infrastructure.compute_type == ComputeType.EKS

class BuildLimitExceeded(ValueError):
    pass


class ApplicationDeploymentService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()
    
    def deploy_application(self, application: Application):
        created_resources = []
        session = None
        image_tag = None
        resolved_sha = None
        build_id = None
        build_task_id = None
        image_digest = None

        try:
            environment = self._validate_infrastructure(application)

            session = self._create_aws_session(application.infrastructure)

            host_mode, app_hostname, _host_reason = (
                self._resolve_host_routing(application, environment, session)
                if not _is_eks(application) else (False, None, "eks")
            )

            image_tag = _image_tag(application)
            self._enforce_build_budgets(application)
            concurrency_key = self._build_concurrency_key(application)
            try:
                handle = self._start_platform_build(application)
                build_id, resolved_sha = handle.build_id, handle.sha
                build_task_id = application.build_task_id
                result = self._wait_for_platform_build(application, handle)
                resolved_sha, image_digest = result.resolved_sha, result.image_digest
            finally:
                self._release_build_concurrency_slot(concurrency_key)

            if _is_eks(application):
                pinned_tag = self._pinned_image_tag(application, resolved_sha)
                return self._deploy_to_eks(
                    session, application, environment, pinned_tag, created_resources,
                    resolved_sha=resolved_sha, image_digest=image_digest, build_id=build_id,
                    build_task_id=build_task_id,
                )

            task_def_arn = self._create_task_definition(
                session, application, environment, resolved_sha=resolved_sha,
                image_digest=image_digest, host_mode=host_mode, app_hostname=app_hostname,
            )
            application.task_definition_arn = task_def_arn
            application.status = 'DEPLOYING'
            application.save(update_fields=['task_definition_arn', 'status'])
            created_resources.append(('task_definition', task_def_arn))

            health_check_path = HOST_MODE_HEALTH_CHECK_PATH if host_mode else '/'
            target_group_arn = self._create_target_group(
                session, application, environment, health_check_path=health_check_path,
            )
            application.target_group_arn = target_group_arn
            application.save(update_fields=['target_group_arn'])
            created_resources.append(('target_group', target_group_arn))

            listener_arn = self._create_ecs_service_with_routing(
                session, application, environment, host_mode, app_hostname, created_resources,
            )

            alb = ALBClient(session)
            alb.verify_target_group_attached(application.target_group_arn, listener_arn)
            logger.info("Target group verified as attached to ALB")

            deployment_url = self._generate_deployment_url(application, environment)
            application.deployment_url = deployment_url
            application.status = 'ACTIVE'
            application.error_message = None
            application.save(update_fields=['deployment_url', 'status', 'error_message'])

            self._record_deployment(
                application, image_tag=self._pinned_image_tag(application, resolved_sha),
                resolved_sha=resolved_sha, status='SUCCEEDED', triggered_by='DEPLOY',
                session=session, environment=environment,
                image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
            )
            logger.info(f"Application {application.name} deployed successfully at {deployment_url}")
            return deployment_url

        except Exception as e:
            logger.exception(f"Deployment failed for application {application.name}")

            if session and created_resources:
                logger.info(f"Cleaning up {len(created_resources)} resources")
                for resource_type, resource_id in reversed(created_resources):
                    try:
                        self._cleanup_resource(session, resource_type, resource_id, application, environment)
                        logger.info(f"Cleaned up {resource_type}: {resource_id}")
                    except Exception as cleanup_error:
                        logger.error(f"Failed to cleanup {resource_type} {resource_id}: {cleanup_error}")

            application.status = 'FAILED'
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=['status', 'error_message'])

            if image_tag:
                failed_tag = self._pinned_image_tag(application, resolved_sha) if resolved_sha else image_tag
                self._record_deployment(
                    application, image_tag=failed_tag, resolved_sha=resolved_sha,
                    status='FAILED', triggered_by='DEPLOY',
                    image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
                )
            raise
    
    def _cleanup_resource(self, session, resource_type, resource_id, application, environment):
        try:
            if resource_type == 'k8s_object':
                EKSDeployer(session, application, environment).delete_object(resource_id)
            elif resource_type == 'ecs_service':
                ecs = ECSClient(session)
                service_name = resource_id.split('/')[-1]
                ecs.client.delete_service(
                    cluster=environment.cluster_arn,
                    service=service_name,
                    force=True
                )
            elif resource_type == 'listener_rule':
                alb = ALBClient(session)
                alb.client.delete_rule(RuleArn=resource_id)
            elif resource_type == 'host_forward_rule':
                alb = ALBClient(session)
                try:
                    alb.client.delete_rule(RuleArn=resource_id)
                except ClientError as e:
                    if e.response['Error']['Code'] != 'RuleNotFound':
                        raise
                application.host_forward_rule_arn = None
                Application.objects.filter(id=application.id).update(host_forward_rule_arn=None)
            elif resource_type == 'target_group':
                alb = ALBClient(session)
                alb.client.delete_target_group(TargetGroupArn=resource_id)
            elif resource_type == 'task_definition':
                ecs = ECSClient(session)
                ecs.client.deregister_task_definition(taskDefinition=resource_id)
        except ClientError as e:
            if e.response['Error']['Code'] not in ['ResourceNotFoundException', 'TargetGroupNotFound']:
                raise
    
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

    def _build_concurrency_key(self, application: Application) -> str:
        return f"builds_concurrent:{application.infrastructure_id}"

    def _enforce_build_budgets(self, application: Application) -> None:
        from django.conf import settings
        from shared.errors.exception import HttpError
        from shared.ratelimit.budget import (
            acquire_concurrency_slot,
            customer_call_budget,
        )

        rate_limit = getattr(settings, 'PLATFORM_BUILD_MAX_PER_USER_PER_HOUR', 20)
        try:
            retry_after = customer_call_budget(application.user_id, 'builds_started', rate_limit, 3600)
        except HttpError as e:
            raise ValueError("Build rate limiter is unavailable — deploy not started") from e
        if retry_after is not None:
            raise BuildLimitExceeded(
                f"Build rate limit exceeded ({rate_limit} builds/hour for this user) — "
                f"try again in {retry_after}s"
            )

        concurrency_limit = getattr(settings, 'PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA', 2)
        build_timeout = getattr(settings, 'PLATFORM_BUILDER_BUILD_TIMEOUT_SECONDS', 1800)
        try:
            acquired = acquire_concurrency_slot(
                self._build_concurrency_key(application), concurrency_limit, build_timeout + 300,
            )
        except HttpError as e:
            raise ValueError("Build concurrency limiter is unavailable — deploy not started") from e
        if not acquired:
            raise BuildLimitExceeded(
                f"Too many concurrent builds for this infrastructure (max {concurrency_limit}) "
                "— try again shortly"
            )

    def _release_build_concurrency_slot(self, key: str) -> None:
        from shared.ratelimit.budget import release_concurrency_slot
        release_concurrency_slot(key)

    def _resolve_sha_for_build(self, application: Application) -> str:
        commit_hash = (application.project_commit_hash or "").strip()
        ref = commit_hash if commit_hash.lower() not in ("", "none", "null") else None
        return resolve_commit_sha(application, ref)

    def _start_platform_build(self, application: Application):
        sha = self._resolve_sha_for_build(application)
        if application.project_commit_hash != sha:
            application.project_commit_hash = sha
            application.save(update_fields=["project_commit_hash"])

        self._abort_if_exited(application)

        handle = platform_builder.start_build(application, application.infrastructure, sha)
        application.build_id = handle.build_id
        application.build_task_id = platform_builder.task_id_from_arn(handle.task_arn)
        application.status = 'BUILDING'
        application.error_message = None
        application.save(update_fields=['build_id', 'build_task_id', 'status', 'error_message'])
        return handle

    def _wait_for_platform_build(self, application: Application, handle):
        result = platform_builder.wait_for_build(handle)
        application.status = 'PUSHING_IMAGE'
        application.save(update_fields=['status'])
        return result

    def _database_env_prefix(self, db_name: str) -> str:
        return re.sub(r'[^A-Z0-9]', '_', db_name.upper())

    def _build_database_injections(self, application: Application) -> tuple[dict, list]:
        from api.models.database import Database

        attached_ids = application.attached_database_ids or []
        if not attached_ids:
            return {}, []

        plain_env = {}
        secrets = []
        for db in Database.objects.filter(
            id__in=attached_ids, status='ACTIVE',
            environment__infrastructure_id=application.infrastructure_id,
        ):
            prefix = self._database_env_prefix(db.name)
            plain_env[f"{prefix}_HOST"] = db.host or ""
            plain_env[f"{prefix}_PORT"] = str(db.port or "")

            if not db.secret_arn:
                continue

            if db.engine == "redis":
                plain_env[f"{prefix}_TLS"] = "true"
                secrets.append({"name": f"{prefix}_AUTH_TOKEN", "valueFrom": f"{db.secret_arn}:auth_token::"})
            else:
                plain_env[f"{prefix}_DB"] = db.name.replace("-", "_")
                secrets.append({"name": f"{prefix}_USERNAME", "valueFrom": f"{db.secret_arn}:username::"})
                secrets.append({"name": f"{prefix}_PASSWORD", "valueFrom": f"{db.secret_arn}:password::"})

        return plain_env, secrets

    def _create_task_definition(self, session, application: Application, environment: Environment,
                                resolved_sha: str | None = None, image_tag: str | None = None,
                                image_digest: str | None = None, host_mode: bool = False,
                                app_hostname: str | None = None):
        ecs = ECSClient(session)
        ecr = ECRClient(session)
        logs = session.client('logs')

        succeeded_before_cache: list[bool] = []

        def succeeded_before() -> bool:
            if not succeeded_before_cache:
                succeeded_before_cache.append(self._has_succeeded_before(application))
            return succeeded_before_cache[0]

        if application.log_group_name:
            log_group_name = application.log_group_name
        else:
            log_group_name = (
                _legacy_ecs_log_group(_slug(application.name)) if succeeded_before()
                else _new_ecs_log_group(application)
            )
            application.log_group_name = log_group_name
            application.save(update_fields=['log_group_name'])

        if application.task_family:
            task_family = application.task_family
        else:
            task_family = (
                _legacy_ecs_task_family(_slug(application.name)) if succeeded_before()
                else _new_ecs_task_family(application)
            )
            application.task_family = task_family
            application.save(update_fields=['task_family'])

        try:
            logs.create_log_group(logGroupName=log_group_name)
            logger.info(f"Created log group {log_group_name}")
        except logs.exceptions.ResourceAlreadyExistsException:
            logger.info(f"Log group {log_group_name} already exists")

        image_tag = image_tag or self._pinned_image_tag(application, resolved_sha)
        image_uri = ecr.get_image_ref(environment.ecr_repository_url, image_tag, image_digest)
        logger.info(f"Task definition for {application.name} pinned to {image_uri}")

        ecr.ensure_lifecycle_policy(ECRClient.repository_name_from_url(environment.ecr_repository_url))

        db_env, db_secrets = self._build_database_injections(application)
        base_envs = {k: v for k, v in (application.envs or {}).items() if k not in db_env}
        envs = {**base_envs, **db_env, 'PORT': str(application.port)}

        task_def_arn = ecs.create_task_definition(
            family=task_family,
            image=image_uri,
            cpu=application.alloted_cpu,
            memory=application.alloted_memory,
            envs=envs,
            execution_role_arn=environment.ecs_task_execution_role_arn,
            container_port=application.port,
            app_name=_slug(application.name),
            secrets=db_secrets,
            tags=app_tags(application.infrastructure_id, _slug(application.name)),
            host_mode=host_mode, app_hostname=app_hostname,
            log_group=log_group_name,
        )

        logger.info(f"Created task definition {task_def_arn}")
        return task_def_arn
    
    def _create_target_group(self, session, application: Application, environment: Environment, health_check_path: str = '/'):
        alb = ALBClient(session)

        if application.target_group_arn:
            try:
                resp = alb.client.describe_target_groups(TargetGroupArns=[application.target_group_arn])
                tg = resp['TargetGroups'][0]
                if tg['VpcId'] == environment.vpc_id:
                    logger.info(f"Reusing existing target group {application.target_group_arn}")
                    alb.modify_target_group(application.target_group_arn, health_check_path)
                    return application.target_group_arn
                else:
                    logger.warning(f"Stored TG is in wrong VPC ({tg['VpcId']} != {environment.vpc_id}), deleting and creating new one")
                    try:
                        alb.client.delete_target_group(TargetGroupArn=application.target_group_arn)
                    except ClientError:
                        pass
            except ClientError as e:
                if e.response['Error']['Code'] != 'TargetGroupNotFound':
                    raise
                logger.info("Stored TG ARN no longer exists, creating new one")

        tg_name = _target_group_name(application)
        target_group_arn = alb.create_target_group(
            name=tg_name, vpc_id=environment.vpc_id, port=80,
            tags=_target_group_tags(application.infrastructure_id, _slug(application.name), application.id),
            health_check_path=health_check_path,
        )
        logger.info(f"Created target group {target_group_arn}")
        return target_group_arn

    def _target_group_is_attached(self, alb: ALBClient, target_group_arn: str) -> bool:
        response = alb.client.describe_target_groups(TargetGroupArns=[target_group_arn])
        return bool(response['TargetGroups'][0].get('LoadBalancerArns'))

    def _create_ecs_service_with_routing(self, session, application: Application, environment: Environment,
                                         host_mode: bool, app_hostname: str | None, created_resources: list) -> str:
        alb = ALBClient(session)
        route_before_create = not self._target_group_is_attached(alb, application.target_group_arn)

        def create_and_wait_healthy():
            service_arn = self._create_ecs_service(session, application, environment)
            application.service_arn = service_arn
            application.desired_count = 1
            application.save(update_fields=['service_arn', 'desired_count'])
            created_resources.append(('ecs_service', service_arn))

            service_name = f"{_slug(application.name)}-service"
            self._wait_for_service_stable_with_refresh(
                application.infrastructure, environment.cluster_arn, service_name,
                expected_task_definition_arn=application.task_definition_arn,
            )
            logger.info(f"Service {service_name} is stable and running")

            self._wait_for_target_healthy(alb, application.target_group_arn, desired_count=application.desired_count)
            logger.info(f"Target group {application.target_group_arn} has healthy targets")

        def route():
            self._abort_if_exited(application)

            self._reserve_host_redirect_priority(alb, application, environment)

            listener_rule_arn, listener_arn = self._configure_alb_routing(session, application, environment)
            application.listener_rule_arn = listener_rule_arn
            application.save(update_fields=['listener_rule_arn'])
            created_resources.append(('listener_rule', listener_rule_arn))

            host_forward_rule_arn = self._configure_host_routing(alb, application, environment, host_mode, app_hostname)
            if host_forward_rule_arn:
                created_resources.append(('host_forward_rule', host_forward_rule_arn))

            return listener_arn

        if route_before_create:
            listener_arn = route()
            create_and_wait_healthy()
        else:
            create_and_wait_healthy()
            listener_arn = route()

        return listener_arn

    def _get_app_sg_name(self, application: Application) -> str:
        return app_security_group_name(application.infrastructure_id)

    def _get_or_create_app_security_group(self, ec2, application: Application, environment: Environment, alb_sg_id: str) -> str:
        sg_id = _shared_get_or_create_app_sg(ec2, application.infrastructure_id, environment.vpc_id)

        for port in {80, application.port}:
            try:
                ec2.authorize_security_group_ingress(
                    GroupId=sg_id,
                    IpPermissions=[{
                        'IpProtocol': 'tcp',
                        'FromPort': port,
                        'ToPort': port,
                        'UserIdGroupPairs': [{'GroupId': alb_sg_id}]
                    }]
                )
            except ClientError as e:
                if 'InvalidPermission.Duplicate' not in str(e):
                    raise

        return sg_id

    def _create_ecs_service(self, session, application: Application, environment: Environment):
        ecs = ECSClient(session)
        ec2 = session.client('ec2')
        
        try:
            vpc_response = ec2.describe_subnets(
                Filters=[
                    {'Name': 'vpc-id', 'Values': [environment.vpc_id]},
                    {'Name': 'tag:Type', 'Values': ['private']}
                ]
            )
            subnet_ids = [subnet['SubnetId'] for subnet in vpc_response['Subnets']]
            
            if not subnet_ids:
                logger.error(
                    "No subnets tagged Type=private in VPC %s — falling back to all subnets with "
                    "assignPublicIp=DISABLED. If any are public/NAT-less, ECR image pull will fail. "
                    "Tag private subnets Type=private and ensure a NAT path.",
                    environment.vpc_id,
                )
                vpc_response = ec2.describe_subnets(
                    Filters=[{'Name': 'vpc-id', 'Values': [environment.vpc_id]}]
                )
                subnet_ids = [subnet['SubnetId'] for subnet in vpc_response['Subnets']]
            
            if not subnet_ids:
                raise ValueError(f"No subnets found in VPC {environment.vpc_id}")
            
            logger.info(f"Using subnets: {subnet_ids}")
        except Exception as e:
            logger.error(f"Failed to get subnets: {e}")
            raise ValueError(f"Failed to get subnets from VPC: {e}")
        
        try:
            alb_sg_id = environment.alb_security_group_id
            if not alb_sg_id:
                raise ValueError("ALB security group ID not found on environment")

            app_sg_id = self._get_or_create_app_security_group(ec2, application, environment, alb_sg_id)
            security_group_ids = [app_sg_id]
            logger.info(f"Using app-specific security group: {app_sg_id}")
        except Exception as e:
            logger.error(f"Failed to configure security groups: {e}")
            raise ValueError(f"Failed to configure security groups: {e}")
        
        self._abort_if_exited(application)
        service_arn = ecs.create_service(
            cluster_arn=environment.cluster_arn,
            service_name=f"{_slug(application.name)}-service",
            task_definition_arn=application.task_definition_arn,
            target_group_arn=application.target_group_arn,
            subnet_ids=subnet_ids,
            security_group_ids=security_group_ids,
            container_name=_ecs_task_family_for(application),
            container_port=application.port,
            use_nginx=True,
            tags=app_tags(application.infrastructure_id, _slug(application.name)),
        )
        
        logger.info(f"Created ECS service {service_arn}")
        return service_arn
    
    def _configure_alb_routing(self, session, application: Application, environment: Environment):
        alb = ALBClient(session)
        
        listener_arn = alb.get_listener_arn(environment.alb_arn)
        if not listener_arn:
            raise ValueError(f"No :80 listener found on ALB {environment.alb_arn}")

        if application.listener_rule_arn:
            try:
                alb.client.delete_rule(RuleArn=application.listener_rule_arn)
                logger.info(f"Deleted old listener rule {application.listener_rule_arn}")
            except ClientError as e:
                if e.response['Error']['Code'] == 'RuleNotFound':
                    logger.info(f"Old listener rule {application.listener_rule_arn} was already absent")
                else:
                    logger.error(f"Could not delete old listener rule {application.listener_rule_arn}: {e}")
                    raise

        priority = alb.get_next_priority(listener_arn)
        slug = _slug(application.name)

        self._abort_if_exited(application)
        listener_rule_arn = alb.create_listener_rule(
            listener_arn=listener_arn,
            target_group_arn=application.target_group_arn,
            path_pattern=[f"/{slug}", f"/{slug}/*"],
            priority=priority,
            tags=app_tags(application.infrastructure_id, slug),
        )

        logger.info(f"Created listener rule {listener_rule_arn}")
        return listener_rule_arn, listener_arn

    def _reserve_host_redirect_priority(self, alb: ALBClient, application: Application, environment: Environment):
        infra = application.infrastructure
        base_domain = self._base_domain()
        if not infra.dns_label or not base_domain:
            return
        try:
            http_listener_arn = alb.get_listener_arn(environment.alb_arn, port=80)
            if http_listener_arn:
                alb.ensure_host_redirect_rule(http_listener_arn, infra.dns_label, base_domain)
        except Exception:
            logger.warning(
                "Could not reserve host-redirect priority for infra %s (non-fatal)",
                infra.id, exc_info=True,
            )

    def _resolve_host_routing(self, application: Application, environment: Environment, session) -> tuple:
        infra = application.infrastructure
        ready, reason = infra_host_ready(infra)
        if not ready:
            return False, None, reason

        try:
            hostname = build_app_hostname(infra.dns_label, _slug(application.name))
        except HostUrlNotAvailable as exc:
            return False, None, exc.reason

        alb = ALBClient(session)
        https_listener_arn = alb.get_listener_arn(environment.alb_arn, port=443)
        if not https_listener_arn:
            logger.warning(
                "infra %s reports https_ready but no :443 listener exists on ALB %s yet — "
                "deploying %s in path mode this time",
                infra.id, environment.alb_arn, application.name,
            )
            return False, None, "https_listener_not_applied"

        return True, hostname, None

    def _configure_host_routing(self, alb: ALBClient, application: Application,
                                environment: Environment, host_mode: bool, app_hostname: str | None):
        self._abort_if_exited(application)
        if not host_mode:
            if application.host_forward_rule_arn:
                self._delete_host_forward_rule(alb, application)
            return None

        infra = application.infrastructure
        https_listener_arn = alb.get_listener_arn(environment.alb_arn, port=443)
        http_listener_arn = alb.get_listener_arn(environment.alb_arn, port=80)
        if not https_listener_arn or not http_listener_arn:
            raise ValueError(
                f"ALB {environment.alb_arn} is missing its :443 or :80 listener — cannot "
                f"configure host-mode routing for {application.name}"
            )

        alb.ensure_host_redirect_rule(http_listener_arn, infra.dns_label, self._base_domain())

        if application.host_forward_rule_arn:
            self._delete_host_forward_rule(alb, application)

        host_forward_rule_arn = alb.create_host_forward_rule(
            https_listener_arn, application.target_group_arn, app_hostname,
            tags=app_tags(application.infrastructure_id, _slug(application.name)),
        )
        application.host_forward_rule_arn = host_forward_rule_arn
        application.save(update_fields=['host_forward_rule_arn'])
        logger.info(f"Configured host-mode routing for {application.name} at https://{app_hostname}")
        return host_forward_rule_arn

    def _delete_host_forward_rule(self, alb: ALBClient, application: Application):
        try:
            alb.client.delete_rule(RuleArn=application.host_forward_rule_arn)
        except ClientError as e:
            if e.response['Error']['Code'] != 'RuleNotFound':
                logger.error(f"Could not delete old host-forward rule {application.host_forward_rule_arn}: {e}")
                raise
        application.host_forward_rule_arn = None
        application.save(update_fields=['host_forward_rule_arn'])

    def _base_domain(self) -> str:
        from django.conf import settings
        return settings.PLATFORM_BASE_DOMAIN

    def _generate_deployment_url(self, application: Application, environment: Environment):
        return f"http://{environment.alb_dns}/{_slug(application.name)}"
    
    def _wait_for_target_healthy(self, alb: ALBClient, target_group_arn: str, desired_count: int = 1, timeout: int = 180):
        import time as _time
        deadline = _time.time() + timeout
        interval = 10
        while _time.time() < deadline:
            resp = alb.client.describe_target_health(TargetGroupArn=target_group_arn)
            healthy = sum(1 for t in resp['TargetHealthDescriptions'] if t['TargetHealth']['State'] == 'healthy')
            logger.info(f"Target group {target_group_arn}: {healthy}/{desired_count} healthy targets")
            if healthy >= desired_count:
                return
            _time.sleep(interval)
        raise Exception(f"Target group {target_group_arn} had no healthy targets after {timeout}s — not routing traffic")

    def _wait_for_service_stable_with_refresh(
        self, infrastructure, cluster_arn, service_name, timeout=300, expected_task_definition_arn=None,
    ):
        logger.info(f"Waiting for service {service_name} to become stable...")
        session = self._create_aws_session(infrastructure)
        ecs = ECSClient(session)
        start_time = time.time()

        while True:
            try:
                ecs.wait_for_service_stable(
                    cluster_arn, service_name, timeout=int(timeout - (time.time() - start_time)),
                    expected_task_definition_arn=expected_task_definition_arn,
                )
                return
            except Exception as e:
                if 'ExpiredToken' in str(e):
                    logger.warning("Token expired during wait, refreshing credentials")
                    session = self._create_aws_session(infrastructure)
                    ecs = ECSClient(session)
                else:
                    raise

    def rollback_application(self, application: Application, target) -> str:
        created_resources = []
        session = None
        environment = None
        try:
            environment = self._validate_infrastructure(application)
            session = self._create_aws_session(application.infrastructure)

            ecr = ECRClient(session)
            repo_name = ECRClient.repository_name_from_url(environment.ecr_repository_url)
            if not ecr.image_exists(repo_name, target.image_tag, digest=target.image_digest):
                raise ValueError(
                    f"Image '{target.image_tag}' is no longer available in the container "
                    "registry — it was likely expired by the ECR retention policy. Choose "
                    "a more recent deployment to roll back to."
                )

            if _is_eks(application):
                deployment_url = self._rollback_eks(session, application, environment, target, created_resources)
            else:
                deployment_url = self._rollback_ecs(session, application, environment, target, created_resources)

        except Exception as e:
            logger.exception(f"Rollback failed for application {application.name}")
            if session and created_resources:
                for resource_type, resource_id in reversed(created_resources):
                    try:
                        self._cleanup_resource(session, resource_type, resource_id, application, environment)
                    except Exception as cleanup_error:
                        logger.error(f"Failed to cleanup {resource_type} {resource_id} during rollback unwind: {cleanup_error}")
            application.status = 'FAILED'
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=['status', 'error_message'])
            self._record_deployment(
                application, image_tag=target.image_tag, resolved_sha=target.commit_sha,
                status='FAILED', triggered_by='ROLLBACK', tag_source=target.tag_source,
                rolled_back_from=target, image_digest=target.image_digest,
            )
            raise

        self._record_deployment(
            application, image_tag=target.image_tag, resolved_sha=target.commit_sha,
            status='SUCCEEDED', triggered_by='ROLLBACK', tag_source=target.tag_source,
            rolled_back_from=target, image_digest=target.image_digest,
        )
        logger.info(f"Application {application.name} rolled back to deployment {target.id}")
        return deployment_url

    def _rollback_ecs(self, session, application: Application, environment: Environment, target,
                      created_resources: list) -> str:
        ecs = ECSClient(session)

        host_mode, app_hostname, _host_reason = self._resolve_host_routing(application, environment, session)

        original = (application.alloted_cpu, application.alloted_memory, application.port)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        recreate = False
        try:
            task_def_arn = self._create_task_definition(
                session, application, environment,
                image_tag=target.image_tag, image_digest=target.image_digest,
                host_mode=host_mode, app_hostname=app_hostname,
            )
            service_name = f"{_slug(application.name)}-service"
            self._abort_if_exited(application)
            try:
                ecs.client.update_service(
                    cluster=environment.cluster_arn,
                    service=service_name,
                    taskDefinition=task_def_arn,
                    forceNewDeployment=True,
                )
            except (ecs.client.exceptions.ServiceNotFoundException,
                    ecs.client.exceptions.ServiceNotActiveException):
                logger.warning(
                    "Rollback target service %s not found/active for %s — recreating it",
                    service_name, application.name,
                )
                recreate = True
        except Exception:
            application.alloted_cpu, application.alloted_memory, application.port = original
            raise

        application.task_definition_arn = task_def_arn
        application.status = 'DEPLOYING'
        application.error_message = None
        application.save(update_fields=[
            'alloted_cpu', 'alloted_memory', 'port', 'task_definition_arn', 'status', 'error_message',
        ])

        alb = ALBClient(session)
        if recreate:
            self._recreate_ecs_service(
                session, application, environment, host_mode, app_hostname, created_resources,
            )
        else:
            self._wait_for_service_stable_with_refresh(
                application.infrastructure, environment.cluster_arn, service_name,
                expected_task_definition_arn=application.task_definition_arn,
            )
            self._wait_for_target_healthy(alb, application.target_group_arn, desired_count=application.desired_count)

            health_check_path = HOST_MODE_HEALTH_CHECK_PATH if host_mode else '/'
            alb.modify_target_group(application.target_group_arn, health_check_path)
            self._configure_host_routing(alb, application, environment, host_mode, app_hostname)

        deployment_url = self._generate_deployment_url(application, environment)
        application.deployment_url = deployment_url
        application.status = 'ACTIVE'
        application.save(update_fields=['deployment_url', 'status'])
        return deployment_url

    def _recreate_ecs_service(self, session, application: Application, environment: Environment,
                              host_mode: bool, app_hostname: str | None, created_resources: list):
        health_check_path = HOST_MODE_HEALTH_CHECK_PATH if host_mode else '/'
        target_group_arn = self._create_target_group(
            session, application, environment, health_check_path=health_check_path,
        )
        application.target_group_arn = target_group_arn
        application.save(update_fields=['target_group_arn'])
        created_resources.append(('target_group', target_group_arn))

        listener_arn = self._create_ecs_service_with_routing(
            session, application, environment, host_mode, app_hostname, created_resources,
        )

        alb = ALBClient(session)
        alb.verify_target_group_attached(application.target_group_arn, listener_arn)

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

    def evaluate_backfill_eligibility(self, application: Application) -> tuple:
        from shared.enums.orchestrator import ComputeType

        if application.infrastructure.exited_at is not None:
            return False, "infrastructure_exited", None
        if _is_eks(application):
            return False, "eks_not_applicable", None
        if application.status != 'ACTIVE':
            return False, f"status_{application.status.lower()}", None
        if application.host_forward_rule_arn:
            return False, "already_host_mode", None
        if application.infrastructure.compute_type != ComputeType.ECS_FARGATE:
            return False, "not_ecs", None

        environment = Environment.objects.filter(infrastructure=application.infrastructure).first()
        if environment is None or environment.status != 'ACTIVE':
            return False, "environment_not_active", None

        target = self._latest_succeeded_deployment(application)
        if target is None:
            return False, "no_deployment_history", None

        session = self._create_aws_session(application.infrastructure)
        host_mode, app_hostname, reason = self._resolve_host_routing(application, environment, session)
        if not host_mode:
            return False, reason, None

        return True, "eligible", {
            "session": session, "environment": environment,
            "target": target, "app_hostname": app_hostname,
        }

    def backfill_host_routing(self, application: Application) -> tuple[bool, str]:
        eligible, reason, ctx = self.evaluate_backfill_eligibility(application)
        if not eligible:
            return False, reason

        session, environment = ctx["session"], ctx["environment"]
        target, app_hostname = ctx["target"], ctx["app_hostname"]

        original_task_definition_arn = application.task_definition_arn
        task_def_arn = self._create_task_definition(
            session, application, environment,
            image_tag=target.image_tag, image_digest=target.image_digest,
            host_mode=True, app_hostname=app_hostname,
        )
        ecs = ECSClient(session)
        service_name = f"{_slug(application.name)}-service"
        self._abort_if_exited(application)
        ecs.client.update_service(
            cluster=environment.cluster_arn, service=service_name,
            taskDefinition=task_def_arn, forceNewDeployment=True,
        )
        application.task_definition_arn = task_def_arn
        application.save(update_fields=['task_definition_arn'])

        try:
            self._wait_for_service_stable_with_refresh(
                application.infrastructure, environment.cluster_arn, service_name,
                expected_task_definition_arn=application.task_definition_arn,
            )
            alb = ALBClient(session)
            self._wait_for_target_healthy(alb, application.target_group_arn, desired_count=application.desired_count)
            alb.modify_target_group(application.target_group_arn, HOST_MODE_HEALTH_CHECK_PATH)
            self._configure_host_routing(alb, application, environment, True, app_hostname)
        except Exception:
            logger.exception(
                f"backfill_host_routing: {application.name} failed after the ECS service "
                "was already moved to the new task definition — rolling back"
            )
            self._rollback_backfill(session, application, environment, service_name, original_task_definition_arn)
            return False, "failed_rolled_back"

        logger.info(f"backfill_host_routing: migrated {application.name} to host mode at https://{app_hostname}")
        return True, "migrated"

    def _rollback_backfill(self, session, application: Application, environment: Environment,
                           service_name: str, original_task_definition_arn: str | None):
        if not original_task_definition_arn:
            logger.warning(
                f"backfill_host_routing: {application.name} has no prior task definition to "
                "roll back to — leaving the new one in place"
            )
            return
        try:
            ecs = ECSClient(session)
            ecs.client.update_service(
                cluster=environment.cluster_arn, service=service_name,
                taskDefinition=original_task_definition_arn, forceNewDeployment=True,
            )
            Application.objects.filter(id=application.id).update(task_definition_arn=original_task_definition_arn)
            application.task_definition_arn = original_task_definition_arn
        except Exception:
            logger.exception(
                f"backfill_host_routing: rollback of {application.name} to "
                f"{original_task_definition_arn} also failed — service left on the new "
                "task definition with incomplete routing"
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
