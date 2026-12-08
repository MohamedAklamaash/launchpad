import logging
import os
import uuid

from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from shared.enums.orchestrator import ComputeType
from shared.resilience.http_client import ResilientHttpClient

from api.common.naming import app_slug, require_k8s_safe_slug
from api.messaging.producer.producer import ApplicationEventProducer
from api.models.application import Application
from api.models.infrastructure import Infrastructure
from api.repositories.application import ApplicationRepository
from api.repositories.infrastructure import InfrastructureRepository
from api.repositories.user import UserRepository
from api.serializers.application import FARGATE_CPU_MEMORY
from api.services.application_cleanup_service import ApplicationCleanupService
from api.services.application_deployment_service import ApplicationDeploymentService
from api.services.deployment_lock import DeploymentLock
from api.services.deployment_queue import DeploymentQueue
from api.services.exit_enforcement import require_not_exited
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import (
    Capability,
    apps_visible_in_infra,
    find_app_with_capability,
    orgs_enabled,
    require_app_capability,
    require_org_capability,
)

logger = logging.getLogger(__name__)


class DeploymentInProgressError(Exception):
    """Raised when an operation can't proceed because a deploy holds the app's lock."""


_CLUSTER_GONE_CODES = {"ResourceNotFoundException", "ClusterNotFoundException"}


class ApplicationService:
    """Primary service for managing applications with resource and auth checks."""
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
    
    def _validate_github_repo(self, project_remote_url: str, github_token: str, inviter_name: str):
        """Validate that project_remote_url belongs to the inviter's GitHub account.
        Raises ValueError on definitive mismatch, or on transient/API failure.
        Must be called OUTSIDE any transaction.atomic block.
        """
        # Normalise once up front — strip trailing slash and .git suffix
        url = project_remote_url.lower().rstrip("/")
        normalized_url = url.removesuffix(".git")
        # Also build the .git variant for comparison
        normalized_url_git = normalized_url + ".git"

        MAX_GITHUB_PAGES = int(os.environ.get('GITHUB_VALIDATION_MAX_PAGES', '100'))
        for page in range(1, MAX_GITHUB_PAGES + 1):
            response = self.github_client.get(
                f"/user/repos?per_page=100&page={page}",
                headers={"Authorization": f"token {github_token}", "Accept": "application/vnd.github.v3+json"}
            )
            if response.status_code != 200:
                raise ValueError("Unable to verify GitHub repository ownership at this time")

            repos = response.json()
            for r in repos:
                for raw in (r.get("html_url", ""), r.get("clone_url", "")):
                    candidate = raw.lower().rstrip("/")
                    candidate_base = candidate.removesuffix(".git")
                    if normalized_url == candidate_base or normalized_url_git == candidate_base + ".git":
                        return  # found — short-circuit immediately

            if len(repos) < 100:
                # Last page reached without a match — definitive rejection
                raise ValueError(f"Selected project {project_remote_url} is not in your inviter's ({inviter_name}) GitHub projects")

        # Exhausted MAX_GITHUB_PAGES without finding or definitively rejecting — treat as transient
        raise ValueError("Unable to verify GitHub repository ownership: too many repositories to scan")

    # Only these keys of the request body reach Application.objects.create(**data).
    # Everything else (ownership, status, ARNs, webhook secret, build/log identifiers,
    # metadata, organization_id) is server-managed, so a new model column is never
    # client-settable by default.
    _CLIENT_CREATE_FIELDS = frozenset({
        "name", "description", "infrastructure_id", "project_remote_url", "project_branch",
        "project_commit_hash", "dockerfile_path", "build_context", "port",
        "alloted_cpu", "alloted_memory", "envs",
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
        # Same infra, and not already torn down — attaching a database from
        # another tenant's infra or one mid/post-delete must fail loudly here,
        # not surface as a broken deploy later.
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
    def _reserve_slug(infra, name, exclude_application_id=None):
        """Every Kubernetes object name derives from app_slug(name), which lowercases and
        rewrites punctuation. The DB constraint is on `name`, so "MyApp" and "myapp" are
        two rows that collapse onto one namespace and silently overwrite each other's
        workload — across users, since an ADMIN may deploy onto someone else's infra.
        Reject the collision here, under a row lock so two concurrent creates cannot race."""
        if not name:
            raise ValueError("Application name is required")

        infra_compute = getattr(infra, "compute_type", ComputeType.ECS_FARGATE)
        if infra_compute == ComputeType.EKS:
            # Fail before the build rather than inside the deployer, which runs after the
            # customer has already paid for an image that could never be deployed.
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
        """The create path builds the model directly, so serializer validation never runs.
        Kubernetes accepts any positive request; only Fargate has a fixed CPU/memory matrix."""
        if cpu <= 0 or memory <= 0:
            raise ValueError("CPU and memory must be greater than zero")
        if getattr(infra, "compute_type", ComputeType.ECS_FARGATE) == ComputeType.EKS:
            if cpu > settings.EKS_MAX_APP_CPU or memory > settings.EKS_MAX_APP_MEMORY:
                raise ValueError(
                    f"Kubernetes applications are limited to {settings.EKS_MAX_APP_CPU} vCPU "
                    f"and {settings.EKS_MAX_APP_MEMORY}GB per application"
                )
            return
        if cpu not in FARGATE_CPU_MEMORY:
            raise ValueError(f"Invalid CPU value. Must be one of: {list(FARGATE_CPU_MEMORY.keys())}")
        min_mem, max_mem = FARGATE_CPU_MEMORY[cpu]
        if not (min_mem <= memory <= max_mem):
            raise ValueError(f"For {cpu} vCPU, memory must be between {min_mem} and {max_mem} GB")

    @transaction.atomic
    def create_application(self, user, data: dict):
        """Create a new application after validating user authorization and infra capacity."""
        attached_ids = data.get("attached_database_ids")
        data = {k: v for k, v in data.items() if k in self._CLIENT_CREATE_FIELDS}
        infra_id = data.get("infrastructure_id")
        if not infra_id:
            raise ValueError("Infrastructure ID is required")

        infra = self.infra_repo.get_infrastructure(infra_id)
        if not infra:
            raise ValueError("Infrastructure not found")

        # Check permissions (SUPER_ADMIN or ADMIN can create) BEFORE the exit check — a
        # non-member must get PermissionError regardless of infra state, not a 409 that
        # leaks whether an infra it has no access to has exited.
        if orgs_enabled():
            try:
                require_org_capability(user, infra, Capability.DEPLOY)
            except LookupError:
                raise ValueError("Infrastructure not found") from None
        elif not InfrastructurePermissions.can_create_application(infra, user.id):
            raise PermissionError("You don't have permission to create applications. Required role: SUPER_ADMIN or ADMIN")
        require_not_exited(infra)

        requested_cpu = float(data.get("alloted_cpu", 0))
        requested_mem = float(data.get("alloted_memory", 0))

        if requested_cpu > infra.max_cpu or requested_mem > infra.max_memory:
            raise ValueError("Requested resources exceed infrastructure absolute limits")

        totals = self.app_repo.get_total_resources_for_infra(infra_id)
        current_cpu = totals.get("total_cpu") or 0
        current_mem = totals.get("total_memory") or 0

        if (current_cpu + requested_cpu) > infra.max_cpu:
            raise ValueError(f"CPU quota exceeded. Available: {infra.max_cpu - current_cpu}")
        if (current_mem + requested_mem) > infra.max_memory:
            raise ValueError(f"Memory quota exceeded. Available: {infra.max_memory - current_mem}")

        project_remote_url = data.get("project_remote_url", "")
        if not project_remote_url:
            raise ValueError("Project remote url is required")

        self._reserve_slug(infra, data.get("name"))
        self._validate_compute_shape(infra, requested_cpu, requested_mem)

        if attached_ids:
            try:
                self._require_database_attach(user, infra, user.id)
            except LookupError:
                raise ValueError("Infrastructure not found") from None
            data["attached_database_ids"] = self._validated_database_ids(infra.id, attached_ids)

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
        """List applications in an infra the caller is allowed to view.

        Gate on membership first — the repo falls back to returning ALL apps in the infra
        when the caller owns none, so without this a non-member could enumerate another
        tenant's app names/ports by passing their infrastructure_id.
        """
        if orgs_enabled():
            return apps_visible_in_infra(actor, infra_id)
        infra = self.infra_repo.get_infrastructure(infra_id)
        if not infra or not InfrastructurePermissions.can_view_application(infra, user_id):
            return []
        return self.app_repo.get_all_for_user(user_id, infra_id)

    def get_application_details(self, user_id: str, app_id: str, actor=None):
        """Get details of a specific application if user is authorized."""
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
        """Delete application DB record immediately; enqueue AWS cleanup async."""
        # H1 security review (REC2): deletion never reads envs — deferring it means an
        # app whose envs value doesn't decrypt can still be deleted.
        if orgs_enabled():
            app = find_app_with_capability(actor, app_id, Capability.DELETE_APPLICATION, defer_envs=True)
            if not app:
                raise PermissionError("Application not found")
        else:
            app = self.app_repo.get_by_id(app_id, defer_envs=True)
            if not app:
                raise PermissionError("Application not found")

            infra = self.infra_repo.get_infrastructure(app.infrastructure_id)
            if not infra:
                raise ValueError("Infrastructure not found")

            if not InfrastructurePermissions.can_delete_application(infra, user_id):
                raise PermissionError("You don't have permission to delete applications. Required role: SUPER_ADMIN or ADMIN")

        # Serialize with any in-flight deploy. A running deploy holds this lock and calls
        # application.save() repeatedly; deleting the row underneath it resurrects it (UUID PK →
        # save() falls back to INSERT) and orphans the AWS resources the deploy is still creating.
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

            result = self.app_repo.delete(app_id)
        finally:
            # Released as soon as the row is gone, not after the cleanup below. The lock only
            # has to cover the row delete (a racing deploy's save() would resurrect it); held
            # any longer, the worker that dequeues the cleanup job this enqueues finds the app
            # still locked by this request — seen on real AWS: the job spent its retries in
            # milliseconds, went to the DLQ, and the app's ECS service kept running.
            lock.release(app_id, lock_owner)

        if any([service_arn, listener_rule_arn, target_group_arn, task_definition_arn,
                runtime_refs, host_forward_rule_arn]):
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
                )
            except Exception as e:
                logger.error(f"Failed to enqueue cleanup for {app_id}: {e} — AWS resources may need manual cleanup")

        # F1b part 3b: custom-domain ALB rules/SNI cert are this app's own resources
        # too, but tracked in CustomDomainRoute (application-service's own record,
        # keyed by application_id — see that model's docstring), not on Application
        # itself, so this doesn't go through the Redis job queue above. Always
        # attempted, even if the app never had a target group (a custom domain can't
        # exist without one, but this must never depend on that invariant holding).
        # infrastructure-service is notified unconditionally (security review
        # RECOMMENDED) — not only when a route existed here — because a still-PENDING
        # domain (claimed but never verified, so never attached in this service at
        # all) also needs its ACM certificate cleaned up there, and this notification
        # is the only signal that ever reaches infrastructure-service that the
        # application is gone.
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

    def nuke_applications_for_infrastructure(self, infrastructure_id: str) -> dict:
        """Force-delete every Application on this infrastructure, synchronously.

        Called only by infrastructure-service's Nuke infrastructure worker over the
        internal channel (api/views/nuke_internal.py) — no owner check here, the same
        trust boundary custom_domains_internal.py documents: infrastructure-service
        already verified ownership before calling this.

        Deliberately synchronous, unlike `delete_application` (which deletes the row
        and hands AWS cleanup to DeploymentQueue for an async worker to pick up): the
        nuke worker's next step is a Terraform destroy of the same ECS cluster/ALB, and
        needs every app's AWS resources (ECS service, listener rule, target group, task
        definition) actually gone first, not merely queued. Calls
        ApplicationCleanupService.cleanup_application directly instead.

        Not gated by DeploymentLock the way delete_application is — a nuke intentionally
        forces through even mid-deploy. An application whose cleanup step raises is
        recorded in `errors` and left in place (still deletable on a retry of the nuke
        run); every other application still gets processed.
        """
        from api.common.naming import ecs_log_group_for
        from api.services.custom_domain_routing import (
            detach_custom_domains_for_application,
            notify_infrastructure_service_of_deleted_application,
        )

        apps = list(Application.objects.filter(infrastructure_id=infrastructure_id))
        deleted_count = 0
        errors = []
        log_groups = []

        for app in apps:
            app_id = str(app.id)
            try:
                if not app.runtime_refs:
                    # ECS apps keep their log group around for debugging (see
                    # ApplicationCleanupService._delete_log_group) — capture the name here so
                    # the nuke worker's own "leftovers" step can delete it explicitly.
                    log_groups.append(ecs_log_group_for(app))

                try:
                    self.cleanup_service.cleanup_application(app)
                except ClientError as e:
                    # A retried nuke runs after terraform already destroyed the cluster
                    # (real AWS: EKS describe_cluster -> ResourceNotFoundException). With
                    # the whole cluster gone there is nothing of this app's left to
                    # remove; any other error still fails the app.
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
        """Deploy an application to AWS infrastructure."""
        app = self.app_repo.get_by_id(app_id)
        if not app:
            raise ValueError("Application not found")
        
        return self.deployment_service.deploy_application(app)
    
    @transaction.atomic
    def update_application(self, user_id: str, app_id: str, update_data: dict, actor=None):
        """Update application configuration.

        Transactional so `_reserve_slug`'s row lock is still held when the new name is
        saved; otherwise two concurrent renames can each pass the collision scan and then
        save names that collapse to the same slug — and so the same Kubernetes resources.
        """
        if orgs_enabled():
            app = find_app_with_capability(actor, app_id, Capability.DEPLOY)
            if not app:
                raise PermissionError("Application not found")
            infra = app.infrastructure
            if 'envs' in update_data:
                require_app_capability(actor, app, Capability.ENV_VARS)
        else:
            app = self.app_repo.get_by_id(app_id)
            if not app:
                raise PermissionError("Application not found")

            infra = self.infra_repo.get_infrastructure(app.infrastructure_id)
            if not infra:
                raise ValueError("Infrastructure not found")

            # Permission check BEFORE the exit check — see create_application's comment.
            if not InfrastructurePermissions.can_update_application(infra, user_id):
                raise PermissionError("You don't have permission to update applications. Required role: SUPER_ADMIN or ADMIN")
        require_not_exited(infra)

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
        
        if 'envs' in update_data:
            app.envs = update_data['envs']
            update_fields.append('envs')

        if 'attached_database_ids' in update_data:
            self._require_database_attach(actor, infra, user_id, app=app)
            app.attached_database_ids = self._validated_database_ids(
                app.infrastructure_id, update_data['attached_database_ids'],
            )
            update_fields.append('attached_database_ids')

        if 'port' in update_data:
            port = int(update_data['port'])
            if not (1024 <= port <= 65535):
                raise ValueError("Port must be between 1024 and 65535")
            app.port = port
            update_fields.append('port')
        
        if 'alloted_cpu' in update_data or 'alloted_memory' in update_data:
            new_cpu = float(update_data.get('alloted_cpu', app.alloted_cpu))
            new_mem = float(update_data.get('alloted_memory', app.alloted_memory))
            
            # Same rule as the create path: the Fargate matrix applies to ECS only,
            # Kubernetes accepts any positive request.
            self._validate_compute_shape(infra, new_cpu, new_mem)

            # Check infrastructure quota
            totals = self.app_repo.get_total_resources_for_infra(app.infrastructure_id)
            current_cpu = (totals.get("total_cpu") or 0) - app.alloted_cpu
            current_mem = (totals.get("total_memory") or 0) - app.alloted_memory
            
            if (current_cpu + new_cpu) > infra.max_cpu:
                raise ValueError(f"CPU quota exceeded. Available: {infra.max_cpu - current_cpu}")
            if (current_mem + new_mem) > infra.max_memory:
                raise ValueError(f"Memory quota exceeded. Available: {infra.max_memory - current_mem}")
            
            app.alloted_cpu = new_cpu
            app.alloted_memory = new_mem
            update_fields.extend(['alloted_cpu', 'alloted_memory'])
        
        if 'project_branch' in update_data:
            app.project_branch = update_data['project_branch'].strip() or app.project_branch
            update_fields.append('project_branch')

        if 'dockerfile_path' in update_data:
            app.dockerfile_path = update_data['dockerfile_path'].strip() or app.dockerfile_path
            update_fields.append('dockerfile_path')

        if update_fields:
            app.save(update_fields=update_fields)
            transaction.on_commit(lambda: ApplicationEventProducer.publish_application_updated(app))

        return app
