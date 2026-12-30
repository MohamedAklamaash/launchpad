import logging
import os
import uuid

from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef
from shared.buildpacks import STRATEGIES, STRATEGY_BUILDPACKS, buildpacks_enabled
from shared.cloud_catalog import (
    MACHINE,
    compute_sizing,
    is_vm,
    machine_size,
    machine_sizes,
)
from shared.enums.orchestrator import ComputeType
from shared.resilience.http_client import ResilientHttpClient

from api.build_commands import (
    COMMAND_FIELDS,
    BuildCommands,
    CommandError,
    check_fits_strategy,
)
from api.common.naming import app_slug, require_k8s_safe_slug
from api.jobs.config import (
    JOB_INPUT_FIELDS,
    job_fields_from,
    job_update_from,
)
from api.messaging.producer.producer import ApplicationEventProducer
from api.models.application import Application
from api.models.infrastructure import Infrastructure
from api.models.pr_preview import PullRequestPreview
from api.repositories.application import ApplicationRepository
from api.repositories.infrastructure import InfrastructureRepository
from api.repositories.user import UserRepository
from api.serializers.application import (
    FARGATE_CPU_MEMORY,
    ApplicationCreateSerializer,
    ApplicationUpdateSerializer,
)
from api.services.application_cleanup_service import ApplicationCleanupService
from api.services.application_deployment_service import ApplicationDeploymentService
from api.services.deploy_quota import charge_deploy_quota
from api.services.deployment_lock import DeploymentLock
from api.services.deployment_queue import DeploymentQueue
from api.services.exit_enforcement import require_accepts_changes
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import (
    Capability,
    apps_visible_in_infra,
    find_app_with_capability,
    orgs_enabled,
    require_app_capability,
    require_org_capability,
)
from api.services.pr_preview_leftovers import leftovers_for
from api.services.pr_preview_settings import apply_preview_settings
from api.services.source_webhook_registration import remove_registered_webhook

logger = logging.getLogger(__name__)


class DeploymentInProgressError(Exception):
    pass


JOB_CONFIG_INPUT_FIELDS = ("schedule", "timezone", "concurrency_policy", "timeout_seconds", "retries")
_CLUSTER_GONE_CODES = {"ResourceNotFoundException", "ClusterNotFoundException"}


class ApplicationService:
    def __init__(self):
        self.app_repo = ApplicationRepository()
        self.infra_repo = InfrastructureRepository()
        self.deployment_service = ApplicationDeploymentService()
        self.cleanup_service = ApplicationCleanupService()
        
        self.user_client = ResilientHttpClient(
            name="UserServiceClient",
            base_url=os.environ.get("USER_SERVICE_URL", "http://localhost:5002")
        )
        self.infra_client = ResilientHttpClient(
            name="InfraServiceClient",
            base_url=os.environ.get("INFRA_SERVICE_URL", "http://localhost:8002")
        )
        self.user_repo = UserRepository()
        self.github_client = ResilientHttpClient(
            name="GitHubClient",
            base_url="https://api.github.com"
        )
    
    @staticmethod
    def _validate_build_strategy(value):
        if value not in STRATEGIES:
            raise ValueError(f"build_strategy must be one of: {', '.join(STRATEGIES)}")
        if value == STRATEGY_BUILDPACKS and not buildpacks_enabled():
            raise ValueError("Buildpacks are not enabled on this Launchpad")

    @staticmethod
    def _check_commands_fit(strategy, commands):
        try:
            check_fits_strategy(strategy, commands)
        except CommandError as e:
            raise ValueError(str(e)) from None

    _CLIENT_CREATE_FIELDS = frozenset({
        "name", "description", "infrastructure_id", "source_provider", "project_remote_url", "project_branch",
        "project_commit_hash", "dockerfile_path", "build_context", "build_strategy", "port",
        "alloted_cpu", "alloted_memory", "machine_size", "envs", *JOB_INPUT_FIELDS,
    })

    @staticmethod
    def _require_database_attach(actor, infra, user_id, app=None):
        if orgs_enabled():
            if app is not None:
                require_app_capability(actor, app, Capability.DATABASES)
            else:
                require_org_capability(actor, infra, Capability.DATABASES)
        elif not InfrastructurePermissions.can_attach_database(infra, user_id):
            raise PermissionError(
                "You don't have permission to attach databases. Required role: SUPER_ADMIN or ADMIN"
            )

    @staticmethod
    def _validated_database_ids(infrastructure_id, ids):
        if not isinstance(ids, list):
            raise ValueError("attached_database_ids must be a list")  # noqa: TRY004
        from api.models.database import Database
        valid_ids = set(
            Database.objects.filter(
                environment__infrastructure_id=infrastructure_id, id__in=ids,
            ).exclude(status__in=['DELETING', 'DELETED']).values_list('id', flat=True)
        )
        requested_ids = {str(i) for i in ids}
        found_ids = {str(i) for i in valid_ids}
        if requested_ids - found_ids:
            raise ValueError(
                f"Unknown or unavailable database id(s): {sorted(requested_ids - found_ids)}"
            )
        return list(requested_ids)

    @staticmethod
    def _validate_payload(serializer_class, data, skip_fields=(), **context):
        serializer = serializer_class(data=data, context=context)
        for field in skip_fields:
            del serializer.fields[field]
        if serializer.is_valid():
            return serializer.validated_data
        field, errors = next(iter(serializer.errors.items()))
        message = errors[0] if isinstance(errors, list) else errors
        label = "" if field == "non_field_errors" else f"{field}: "
        raise ValueError(f"{label}{message}")

    @staticmethod
    def _reserve_slug(infra, name, exclude_application_id=None):
        if not name:
            raise ValueError("Application name is required")

        infra_compute = getattr(infra, "compute_type", ComputeType.ECS_FARGATE)
        if infra_compute == ComputeType.EKS:
            slug = require_k8s_safe_slug(name)
        else:
            slug = app_slug(name)

        with transaction.atomic():
            Infrastructure.objects.select_for_update().filter(id=infra.id).first()
            clashes = Application.objects.filter(infrastructure_id=infra.id)
            if exclude_application_id:
                clashes = clashes.exclude(id=exclude_application_id)
            for existing in clashes.only("id", "name"):
                if app_slug(existing.name) == slug:
                    raise ValueError(
                        f"An application named '{existing.name}' already exists on this "
                        f"infrastructure and resolves to the same identifier '{slug}'."
                    )
        return slug

    @staticmethod
    def _validate_compute_shape(infra, cpu, memory):
        if cpu <= 0 or memory <= 0:
            raise ValueError("CPU and memory must be greater than zero")
        if getattr(infra, "compute_type", ComputeType.ECS_FARGATE) == ComputeType.EKS:
            if cpu > settings.EKS_MAX_APP_CPU or memory > settings.EKS_MAX_APP_MEMORY:
                raise ValueError(
                    f"Kubernetes applications are limited to {settings.EKS_MAX_APP_CPU} vCPU "
                    f"and {settings.EKS_MAX_APP_MEMORY}GB per application"
                )
            return
        if is_vm(getattr(infra, "compute_type", None)):
            return
        if cpu not in FARGATE_CPU_MEMORY:
            raise ValueError(f"Invalid CPU value. Must be one of: {list(FARGATE_CPU_MEMORY.keys())}")
        min_mem, max_mem = FARGATE_CPU_MEMORY[cpu]
        if not (min_mem <= memory <= max_mem):
            raise ValueError(f"For {cpu} vCPU, memory must be between {min_mem} and {max_mem} GB")

    @transaction.atomic
    def create_application(self, user, data: dict):
        attached_ids = data.get("attached_database_ids")
        data = {k: v for k, v in data.items() if k in self._CLIENT_CREATE_FIELDS}
        infra_id = data.get("infrastructure_id")
        if not infra_id:
            raise ValueError("Infrastructure ID is required")

        infra = self.infra_repo.get_infrastructure(infra_id)
        if not infra:
            raise ValueError("Infrastructure not found")

        if orgs_enabled():
            try:
                require_org_capability(user, infra, Capability.DEPLOY)
            except LookupError:
                raise ValueError("Infrastructure not found") from None
        elif not InfrastructurePermissions.can_create_application(infra, user.id):
            raise PermissionError("You don't have permission to create applications. Required role: SUPER_ADMIN or ADMIN")
        require_accepts_changes(infra)
        validated = self._validate_payload(
            ApplicationCreateSerializer, data, skip_fields=("name",), compute_type=infra.compute_type,
        )

        requested_cpu = validated["alloted_cpu"]
        requested_mem = validated["alloted_memory"]
        data["alloted_cpu"], data["alloted_memory"] = requested_cpu, requested_mem
        data["machine_size"] = validated.get("machine_size", "")

        project_remote_url = data.get("project_remote_url", "")
        if not project_remote_url:
            raise ValueError("Project remote url is required")

        data.update(job_fields_from(data, infra.compute_type))
        self._check_commands_fit(data.get("build_strategy"), BuildCommands(data["install_command"], data["build_command"], data["start_command"]))
        data = {k: v for k, v in data.items() if k not in JOB_CONFIG_INPUT_FIELDS}

        self._reserve_slug(infra, data.get("name"))
        self._validate_compute_shape(infra, requested_cpu, requested_mem)

        if attached_ids:
            try:
                self._require_database_attach(user, infra, user.id)
            except LookupError:
                raise ValueError("Infrastructure not found") from None
            data["attached_database_ids"] = self._validated_database_ids(infra.id, attached_ids)

        charge_deploy_quota(user_id=user.id, organization_id=infra.organization_id, builds=True)
        data["user"] = user
        data["organization_id"] = infra.organization_id
        app = self.app_repo.create(data)
        
        app_id_str = str(app.id)
        infra_id_str = str(app.infrastructure_id)
        transaction.on_commit(lambda: DeploymentQueue.enqueue_deployment(app_id_str, infra_id_str))

        ApplicationEventProducer.publish_application_created(
            app.id, app.infrastructure_id, app.name, user.id,
            alloted_cpu=app.alloted_cpu, alloted_memory=app.alloted_memory,
        )
        
        return app

    def get_user_applications(self, user_id: str, infra_id: str, actor=None):
        if orgs_enabled():
            return apps_visible_in_infra(actor, infra_id)
        infra = self.infra_repo.get_infrastructure(infra_id)
        if not infra or not InfrastructurePermissions.can_view_application(infra, user_id):
            return []
        return self.app_repo.get_all_for_user(user_id, infra_id)

    def get_application_details(self, user_id: str, app_id: str, actor=None):
        if orgs_enabled():
            return find_app_with_capability(actor, app_id, Capability.VIEW)
        app = self.app_repo.get_by_id(app_id)
        if not app:
            return None
        infra = self.infra_repo.get_infrastructure(app.infrastructure_id)
        if not infra or not InfrastructurePermissions.can_view_application(infra, user_id):
            return None
        return app

    def delete_application(self, user_id: str, app_id: str, actor=None):
        if orgs_enabled():
            app = find_app_with_capability(actor, app_id, Capability.DELETE_APPLICATION, defer_envs=True)
            if not app:
                raise LookupError("Application not found")
        else:
            app = self.app_repo.get_by_id(app_id, defer_envs=True)
            if not app:
                raise LookupError("Application not found")

            infra = self.infra_repo.get_infrastructure(app.infrastructure_id)
            if not infra:
                raise ValueError("Infrastructure not found")

            if not InfrastructurePermissions.can_delete_application(infra, user_id):
                raise PermissionError("You don't have permission to delete applications. Required role: SUPER_ADMIN or ADMIN")

        self._teardown_previews(app)
        remove_registered_webhook(app)
        return self.teardown_application(app, app_id)

    def _teardown_previews(self, app):
        for preview in Application.objects.filter(pr_preview__parent_id=app.id).defer("envs"):
            self.teardown_application(preview)

    def teardown_application(self, app, app_id=None):
        app_id = app_id if app_id is not None else str(app.id)
        lock = DeploymentLock()
        lock_owner = f"delete-{uuid.uuid4().hex[:8]}"
        if not lock.acquire(app_id, lock_owner):
            raise DeploymentInProgressError(
                "Application is being deployed; try deleting again once the deploy finishes."
            )
        try:
            infrastructure_id = str(app.infrastructure_id)
            service_arn = app.service_arn
            listener_rule_arn = app.listener_rule_arn
            target_group_arn = app.target_group_arn
            task_definition_arn = app.task_definition_arn
            runtime_refs = app.runtime_refs
            host_forward_rule_arn = app.host_forward_rule_arn
            preview_leftovers = leftovers_for(app)
            job_refs = (app.job_state or {}).get('refs')

            result = self.app_repo.delete(app_id)
        finally:
            lock.release(app_id, lock_owner)

        if preview_leftovers or any([service_arn, listener_rule_arn, target_group_arn, task_definition_arn,
                                     runtime_refs, host_forward_rule_arn, job_refs]):
            try:
                DeploymentQueue.enqueue_cleanup(
                    app_id=app_id,
                    infrastructure_id=infrastructure_id,
                    service_arn=service_arn,
                    listener_rule_arn=listener_rule_arn,
                    target_group_arn=target_group_arn,
                    task_definition_arn=task_definition_arn,
                    runtime=(runtime_refs or {}).get('runtime'),
                    refs=runtime_refs,
                    host_forward_rule_arn=host_forward_rule_arn,
                    **({"preview_leftovers": preview_leftovers} if preview_leftovers else {}),
                    job_refs=job_refs,
                )
            except Exception as e:
                logger.error(f"Failed to enqueue cleanup for {app_id}: {e} — AWS resources may need manual cleanup")

        try:
            from api.services.custom_domain_routing import (
                detach_custom_domains_for_application,
                notify_infrastructure_service_of_deleted_application,
            )
            detach_custom_domains_for_application(app_id)
            notify_infrastructure_service_of_deleted_application(infrastructure_id, app_id)
        except Exception:
            logger.warning(
                "custom-domain cleanup failed for deleted application %s (non-fatal)",
                app_id, exc_info=True,
            )

        ApplicationEventProducer.publish_application_deleted(app_id)

        return result

    def teardown_inventory_for_infrastructure(self, infrastructure_id: str) -> dict:
        """Read-only: what each application left in the customer's registry and on GitHub, for the
        teardown orchestrator's checklist and the provider's image cleanup."""
        from api.common.naming import image_ref
        from api.models.deployment import Deployment
        from api.models.environment import Environment

        environment = Environment.objects.filter(infrastructure_id=infrastructure_id).first()
        registry = getattr(environment, "ecr_repository_url", None) or ""
        applications = []
        for app in Application.objects.filter(infrastructure_id=infrastructure_id).order_by("name"):
            tags = sorted(set(
                Deployment.objects.filter(application_id=app.id).values_list("image_tag", flat=True)
            ) - {""})
            repository = image_ref(registry, app.name, "x").rsplit(":", 1)[0] if registry else ""
            applications.append({
                "app_id": str(app.id),
                "name": app.name,
                "image_repository": repository,
                "tags": tags,
                "repository_url": app.project_remote_url or "",
                "webhook_configured": bool(app.github_webhook_secret),
            })
        return {"applications": applications}

    def nuke_applications_for_infrastructure(self, infrastructure_id: str) -> dict:
        from api.common.naming import ecs_log_group_for
        from api.services.custom_domain_routing import (
            detach_custom_domains_for_application,
            notify_infrastructure_service_of_deleted_application,
        )

        apps = list(
            Application.objects.filter(infrastructure_id=infrastructure_id)
            .annotate(is_preview=Exists(PullRequestPreview.objects.filter(application_id=OuterRef("pk"))))
            .order_by("-is_preview")
        )
        deleted_count = 0
        errors = []
        log_groups = []

        for app in apps:
            app_id = str(app.id)
            try:
                if not app.runtime_refs:
                    log_groups.append(ecs_log_group_for(app))

                try:
                    self.cleanup_service.cleanup_application(app)
                except ClientError as e:
                    if e.response.get("Error", {}).get("Code") not in _CLUSTER_GONE_CODES:
                        raise
                    logger.info(f"Nuke: cluster for application {app_id} already gone; removing its record")
                self.app_repo.delete(app_id)
                deleted_count += 1

                try:
                    detach_custom_domains_for_application(app_id)
                    notify_infrastructure_service_of_deleted_application(infrastructure_id, app_id)
                except Exception:
                    logger.warning(
                        "custom-domain cleanup failed for nuked application %s (non-fatal)",
                        app_id, exc_info=True,
                    )
                ApplicationEventProducer.publish_application_deleted(app_id)
            except Exception as e:
                logger.exception(f"Nuke: failed to clean up application {app_id}")
                errors.append({"application_id": app_id, "error": str(e)})

        return {"deleted_count": deleted_count, "errors": errors, "log_groups": log_groups}

    def deploy_application(self, app_id: str):
        app = self.app_repo.get_by_id(app_id)
        if not app:
            raise ValueError("Application not found")
        
        return self.deployment_service.deploy_application(app)
    
    @transaction.atomic
    def update_application(self, user_id: str, app_id: str, update_data: dict, actor=None):
        if orgs_enabled():
            app = find_app_with_capability(actor, app_id, Capability.DEPLOY)
            if not app:
                return None
            infra = app.infrastructure
            if 'envs' in update_data:
                require_app_capability(actor, app, Capability.ENV_VARS)
        else:
            app = self.app_repo.get_by_id(app_id)
            if not app:
                return None

            infra = self.infra_repo.get_infrastructure(app.infrastructure_id)
            if not infra:
                raise ValueError("Infrastructure not found")

            if not InfrastructurePermissions.can_update_application(infra, user_id):
                raise PermissionError("You don't have permission to update applications. Required role: SUPER_ADMIN or ADMIN")
        require_accepts_changes(infra)
        self._validate_payload(
            ApplicationUpdateSerializer,
            {k: update_data[k] for k in ("description", "envs") if k in update_data},
        )

        update_fields = []

        if 'name' in update_data:
            new_name = update_data['name'].strip()
            if not new_name:
                raise ValueError("Name cannot be empty")
            self._reserve_slug(infra, new_name, exclude_application_id=app.id)
            app.name = new_name
            update_fields.append('name')

        if 'description' in update_data:
            app.description = update_data['description']
            update_fields.append('description')
        
        if 'alerts_enabled' in update_data:
            if not isinstance(update_data['alerts_enabled'], bool):
                raise ValueError("alerts_enabled must be true or false")
            app.alerts_enabled = update_data['alerts_enabled']
            update_fields.append('alerts_enabled')

        if 'envs' in update_data:
            app.envs = update_data['envs']
            update_fields.append('envs')

        if 'attached_database_ids' in update_data:
            self._require_database_attach(actor, infra, user_id, app=app)
            app.attached_database_ids = self._validated_database_ids(
                app.infrastructure_id, update_data['attached_database_ids'],
            )
            update_fields.append('attached_database_ids')

        for column, value in job_update_from(app, update_data).items():
            setattr(app, column, value)
            update_fields.append(column)
        if 'build_strategy' in update_data or any(f in update_data for f in COMMAND_FIELDS):
            self._check_commands_fit(update_data.get('build_strategy', app.build_strategy), BuildCommands.of(app))

        if 'port' in update_data:
            port = int(update_data['port'])
            if not (1 <= port <= 65535):
                raise ValueError("Port must be between 1 and 65535")
            app.port = port
            update_fields.append('port')
        
        machine_sizing = compute_sizing(getattr(infra, "compute_type", None)) == MACHINE
        if machine_sizing and 'machine_size' in update_data:
            size = machine_size(infra.compute_type, update_data['machine_size'])
            if size is None:
                offered = [m.id for m in machine_sizes(infra.compute_type)]
                raise ValueError(f"Unknown machine size '{update_data['machine_size']}'. Choose one of: {offered}")
            update_data = {**update_data, 'alloted_cpu': size.vcpu, 'alloted_memory': size.memory_gb}
            app.machine_size = size.id
            update_fields.append('machine_size')
        elif machine_sizing:
            update_data = {k: v for k, v in update_data.items() if k not in ('alloted_cpu', 'alloted_memory')}

        if 'alloted_cpu' in update_data or 'alloted_memory' in update_data:
            new_cpu = float(update_data.get('alloted_cpu', app.alloted_cpu))
            new_mem = float(update_data.get('alloted_memory', app.alloted_memory))
            
            self._validate_compute_shape(infra, new_cpu, new_mem)

            app.alloted_cpu = new_cpu
            app.alloted_memory = new_mem
            update_fields.extend(['alloted_cpu', 'alloted_memory'])
        
        if 'project_branch' in update_data:
            app.project_branch = update_data['project_branch'].strip() or app.project_branch
            update_fields.append('project_branch')

        if 'dockerfile_path' in update_data:
            app.dockerfile_path = update_data['dockerfile_path'].strip() or app.dockerfile_path
            update_fields.append('dockerfile_path')

        def preview_databases(ids):
            self._require_database_attach(actor, infra, user_id, app=app)
            return self._validated_database_ids(app.infrastructure_id, ids)

        update_fields.extend(apply_preview_settings(app, update_data, preview_databases))
        if 'build_strategy' in update_data:
            self._validate_build_strategy(update_data['build_strategy'])
            app.build_strategy = update_data['build_strategy']
            update_fields.append('build_strategy')

        if update_fields:
            app.save(update_fields=update_fields)
            transaction.on_commit(lambda: ApplicationEventProducer.publish_application_updated(app))

        return app
