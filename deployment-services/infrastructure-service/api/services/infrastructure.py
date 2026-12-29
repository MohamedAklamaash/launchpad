import ipaddress
import logging
import os
import re
import uuid

from api.cloud_providers.registry import adapter_for
from api.common.envs.application import app_config
from api.models.environment import Environment
from api.repositories.infrastructure import InfrastructureRepository
from api.serializers.infrastructure import InfrastructureSerializer
from api.services import onboarding as onboarding_service
from api.services import ttl
from api.services.infra_queue import InfraQueue
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import (
    Capability,
    find_infra_with_capability,
    org_infrastructures,
    orgs_enabled,
    require_token_org_capability,
)
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from shared import kill_switch
from shared.cloud_catalog import PROVIDER_IDS
from shared.enums.orchestrator import ComputeType
from shared.errors.exception import HttpError
from shared.mode import is_dev_mode
from shared.resilience.circuit_breaker import CircuitBreaker
from shared.utils.org_id import personal_org_id

logger = logging.getLogger(__name__)

_AWS_ACCOUNT_ID = re.compile(r"[0-9]{12}")
_AWS_REGION = re.compile(r"[a-z]{2}-(gov-)?[a-z]+-\d")


def normalize_account_id(code) -> str:
    account_id = str(code).strip()
    if not _AWS_ACCOUNT_ID.fullmatch(account_id):
        raise ValueError("AWS Account ID must be exactly 12 digits.")
    return account_id

def validate_vpc_cidr(value) -> None:
    try:
        ipaddress.ip_network(str(value), strict=True)
    except ValueError:
        raise ValueError("Invalid vpc_cidr")


def validate_infra_resource_ceiling(value, *, field_name: str) -> float:
    cap = settings.INFRA_MAX_CPU_VCPU if field_name == "max_cpu" else settings.INFRA_MAX_MEMORY_GB
    if value is None:
        raise ValueError(f"{field_name} is required.")
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be a number.")
    if not (0 < numeric <= cap):
        raise ValueError(f"{field_name} must be greater than 0 and at most {cap}.")
    return numeric


def validate_aws_region(value) -> None:
    if not isinstance(value, str) or not _AWS_REGION.fullmatch(value):
        raise ValueError("Invalid aws_region")


def validate_infra_metadata(metadata: dict) -> dict:
    cleaned = {
        k: v for k, v in metadata.items()
        if k not in {"aws_access_key_id", "aws_secret_access_key", "aws_session_token"}
    }

    if cleaned.get("aws_region") is not None:
        validate_aws_region(cleaned["aws_region"])
    if cleaned.get("vpc_cidr") is not None:
        validate_vpc_cidr(cleaned["vpc_cidr"])

    version = cleaned.get("cluster_version")
    if version is not None:
        from api.services.terraform_worker import EKS_SUPPORTED_CLUSTER_VERSIONS
        if str(version) not in EKS_SUPPORTED_CLUSTER_VERSIONS:
            raise ValueError(
                f"Invalid cluster_version. Must be one of: {', '.join(sorted(EKS_SUPPORTED_CLUSTER_VERSIONS))}."
            )

    return cleaned


cloud_cb = CircuitBreaker(
    name="CloudProviderAPI",
    failure_threshold=int(os.environ.get("CB_FAILURE_THRESHOLD", "5")),
    timeout=float(os.environ.get("CB_TIMEOUT_MS", "30000")) / 1000.0,
    success_threshold=int(os.environ.get("CB_SUCCESS_THRESHOLD", "2"))
)


class InfrastructureService:
    def __init__(self):
        self.repo = InfrastructureRepository()

    def get_all_for_user(self, user_id, actor=None):
        if orgs_enabled():
            return InfrastructureSerializer.serialize_list(org_infrastructures(actor))
        infras = self.repo.get_all_for_user(user_id)
        return InfrastructureSerializer.serialize_list(infras)

    def get_infrastructure(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            infra = find_infra_with_capability(actor, infra_id, Capability.VIEW)
        else:
            infra = self.repo.get_by_id(user_id, infra_id)
        if infra:
            return InfrastructureSerializer.serialize_instance(infra)
        return None

    @staticmethod
    def _creation_scope(user_id, actor):
        if not orgs_enabled():
            try:
                return personal_org_id(user_id), False
            except (ValueError, TypeError):
                raise HttpError(
                    message="Invalid user", status_code=400,
                    details="The user id is not a valid UUID.",
                ) from None
        try:
            org_id, role = require_token_org_capability(actor, Capability.CREATE_INFRASTRUCTURE)
            return org_id, role != "owner"
        except (LookupError, PermissionError):
            raise HttpError(
                message="Unauthorized", status_code=403,
                details="Only an owner or admin of the active organization can create an infrastructure.",
            ) from None

    def create_infrastructure(self, user_id, infra_data, actor=None):
        kill_switch.require_running()
        correlation_id = str(uuid.uuid4())

        ALLOWED_CREATE_FIELDS = {
            "name", "cloud_provider", "compute_type", "max_cpu", "max_memory", "code", "metadata", "region",
        }
        ttl_hours = ttl.parse_create_hours(infra_data.get("ttl_hours"))
        infra_data = {k: v for k, v in infra_data.items() if k in ALLOWED_CREATE_FIELDS}
        infra_data["max_cpu"] = validate_infra_resource_ceiling(infra_data.get("max_cpu"), field_name="max_cpu")
        infra_data["max_memory"] = validate_infra_resource_ceiling(infra_data.get("max_memory"), field_name="max_memory")
        adapter = adapter_for(infra_data.get("cloud_provider"))
        compute_type = infra_data.pop("compute_type", None)
        if compute_type is not None:
            compute_type = str(compute_type).lower()
            allowed = adapter.catalog.compute_ids() if adapter else ComputeType.values
            if compute_type not in allowed:
                raise ValueError(f"Invalid compute_type. Must be one of: {', '.join(allowed)}.")
            if adapter is not None and not adapter.compute_enabled(compute_type):
                raise ValueError(f"{adapter.catalog.compute_label(compute_type)} is not enabled on this platform.")
            infra_data["compute_type"] = compute_type
        if adapter is None:
            raise ValueError(f"cloud_provider must be one of: {', '.join(PROVIDER_IDS)}.")
        if not adapter.available():
            raise ValueError(adapter.unavailable_message())
        infra_data["cloud_provider"] = adapter.provider_id
        infra_data.setdefault("compute_type", adapter.catalog.default_compute)
        raw_region = infra_data.pop("region", None)
        region = str(raw_region).strip() if raw_region not in (None, "") else None
        infra_data["region"], metadata = adapter.resolve_region(region, infra_data.get("metadata"))
        if metadata is not None:
            infra_data["metadata"] = metadata
        if isinstance(infra_data.get("metadata"), dict):
            infra_data["metadata"] = validate_infra_metadata(infra_data["metadata"])
        infra_data["code"] = adapter.normalize_code(infra_data.get("code"))
        adapter.check_platform_ready()

        dev_mode = is_dev_mode(app_config.mode)
        infra_data.pop("is_mock", None)
        infra_data["organization_id"], infra_data["created_by_non_owner_under_orgs"] = (
            self._creation_scope(user_id, actor)
        )

        with transaction.atomic():
            infra = self.repo.create(user_id, infra_data, require_global_super_admin=not orgs_enabled())

            if dev_mode:
                infra.is_mock = True
                infra.save(update_fields=["is_mock"])
                logger.warning(
                    "MOCK infrastructure created in dev mode",
                    extra={"infra_id": str(infra.id), "user_id": str(user_id), "is_mock": True},
                )

            Environment.objects.create(
                infrastructure=infra,
                status='PENDING'
            )

            ttl.apply_on_create(infra, ttl_hours)
            onboarding_token = infra.issue_onboarding_token()
            infra.mint_dns_label()
            extras = adapter.onboarding_extras(infra)

            serialized_infra = InfrastructureSerializer.serialize_instance(infra)
            serialized_infra.update(extras)
            infra_id = serialized_infra["id"]

        logger.info(
            f"Infrastructure {infra_id} created; awaiting onboarding callback to provision",
            extra={"correlation_id": correlation_id, "infra_id": infra_id, "user_id": str(user_id)}
        )
        serialized_infra["onboarding_token"] = onboarding_token
        return serialized_infra

    def reissue_onboarding_token(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            infra = find_infra_with_capability(actor, infra_id, Capability.MANAGE_INFRASTRUCTURE)
            if not infra:
                return None
        else:
            infra = self.repo.get_by_id(user_id, infra_id)
            if not infra:
                return None
            if not InfrastructurePermissions.can_update_infrastructure(infra, user_id):
                raise PermissionError("Only the infrastructure owner can reissue its onboarding token")
        adapter = adapter_for(infra.cloud_provider)
        if infra.is_cloud_authenticated and not (adapter and adapter.reconnectable):
            raise ValueError("Infrastructure is already onboarded; no onboarding token is needed.")
        onboarding_token = infra.issue_onboarding_token()
        extras = adapter.onboarding_extras(infra) if adapter else {}
        serialized_infra = InfrastructureSerializer.serialize_instance(infra)
        serialized_infra.update(extras)
        serialized_infra["onboarding_token"] = onboarding_token
        return serialized_infra

    def claim_and_authenticate(self, infra, mode=None):
        return onboarding_service.claim_and_authenticate(infra, mode)

    def release_onboarding_token_claim(self, infra_id) -> None:
        onboarding_service.release_onboarding_token_claim(infra_id)

    def finish_onboarding(self, infra, *, policy_version=None, cfn_stack_name=None, sibling_targets=None) -> dict:
        return onboarding_service.finish_onboarding(
            infra, policy_version=policy_version, cfn_stack_name=cfn_stack_name,
            sibling_targets=sibling_targets,
        )

    def write_policy_state(self, infra, *, policy_version=None, cfn_stack_name=None, sibling_targets=None) -> None:
        onboarding_service.write_policy_state(
            infra, policy_version=policy_version, cfn_stack_name=cfn_stack_name,
            sibling_targets=sibling_targets,
        )

    @staticmethod
    def _assert_dns_teardown_complete(infra_id):
        from api.services.platform_dns.teardown import has_live_dns_state
        if has_live_dns_state(infra_id):
            from api.services.platform_dns.producer import request_dns_reconcile
            try:
                request_dns_reconcile(infra_id, coalesce=False)
            except Exception:
                logger.warning(f"platform DNS reconcile request failed for {infra_id} (non-fatal)", exc_info=True)
            raise ValueError(
                "Cannot delete infrastructure: platform DNS records for it are still "
                "live. Wait for DNS teardown to complete and try again."
            )

    def _enqueue_env_destroy(self, env, infra_id):
        env.status = 'DESTROYING'
        env.save(update_fields=['status'])
        if not InfraQueue.enqueue_destroy(str(infra_id)):
            InfraQueue.release_lock(str(infra_id))
            InfraQueue.enqueue_destroy(str(infra_id))
        logger.info(f"Infrastructure {infra_id} destroy enqueued")

    def delete_infrastructure(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            infra = find_infra_with_capability(actor, infra_id, Capability.DELETE_INFRASTRUCTURE)
            if not infra:
                return False
        else:
            infra = self.repo.get_by_id(user_id, infra_id)
            if not infra:
                return False
            if not InfrastructurePermissions.can_delete_infrastructure(infra, user_id):
                raise PermissionError("Only the infrastructure owner can delete it")

        from api.services import application_mirror
        try:
            app_count = application_mirror.reconcile(infra_id).upstream
        except application_mirror.ApplicationMirrorUnavailable as exc:
            logger.warning(f"Cannot confirm applications for {infra_id} before delete: {exc}")
            raise ValueError(
                "Cannot delete infrastructure right now: Launchpad could not confirm that it has no "
                "applications left. Try again in a minute."
            ) from exc
        if app_count > 0:
            raise ValueError(f"Cannot delete infrastructure. {app_count} application(s) still exist. Delete all applications first.")

        if adapter_for(infra.cloud_provider).provisions_environment:
            try:
                env = Environment.objects.get(infrastructure_id=infra_id)

                if env.status in ('PROVISIONING', 'UPDATING'):
                    raise ValueError(f"Cannot delete while status is {env.status}. Wait for the operation to complete.")

                if env.status == 'DESTROYING':
                    raise ValueError("Infrastructure is already being destroyed.")

                never_provisioned = (
                    env.status == 'ERROR'
                    and not infra.is_cloud_authenticated
                    and env.first_activated_at is None
                )
                if env.status == 'ACTIVE' or (env.status == 'ERROR' and not never_provisioned):
                    from api.models.database import Database
                    live_dbs = Database.objects.filter(environment=env).exclude(status='DELETED')
                    if live_dbs.exists():
                        raise ValueError(
                            f"Cannot delete infrastructure. {live_dbs.count()} database(s) still "
                            "exist. Delete all databases first."
                        )
                    self._enqueue_env_destroy(env, infra_id)
                    return True

                self._assert_dns_teardown_complete(infra_id)
                logger.info(f"Infrastructure {infra_id} in {env.status} state, deleting records")
                env.delete()

            except Environment.DoesNotExist:
                self._assert_dns_teardown_complete(infra_id)
                logger.warning(f"No environment found for infrastructure {infra_id}, deleting record")

        deleted = self.repo.delete(user_id, infra_id, by_owner=not orgs_enabled())
        if deleted:
            try:
                from api.messaging.producer.producer import infra_producer
                infra_producer.publish_infrastructure_deleted(user_id=user_id, infra_id=infra_id)
            except Exception:
                logger.exception(
                    f"Failed to publish infrastructure.deleted for {infra_id}"
                )
        return deleted

    def remove_invited_user(self, owner_id, infra_id, target_user_id, actor=None):
        from api.models.user import User
        if orgs_enabled():
            infra = find_infra_with_capability(actor, infra_id, Capability.MANAGE_INFRASTRUCTURE)
            if not infra:
                return False
        else:
            infra = self.repo.get_by_id(owner_id, infra_id)
            if not infra:
                return False
            if str(infra.user_id) != str(owner_id):
                raise PermissionError("Only the infrastructure owner can remove users")
        try:
            target_user = infra.invited_users.get(id=target_user_id)
        except (User.DoesNotExist, ValueError, ValidationError):
            return False
        infra.invited_users.remove(target_user)
        try:
            from api.messaging.producer.producer import infra_producer
            infra_producer.publish_infrastructure_user_removed(
                infra_id=infra_id, removed_user_id=target_user_id
            )
        except Exception:
            logger.exception(
                f"Failed to publish infrastructure.user_removed for {infra_id}/{target_user_id}",
            )
        return True
    
    def update_infrastructure_config(self, user_id, infra_id, update_data, actor=None):
        if orgs_enabled():
            infra = find_infra_with_capability(actor, infra_id, Capability.MANAGE_INFRASTRUCTURE)
            if not infra:
                return None
        else:
            infra = self.repo.get_by_id(user_id, infra_id)
            if not infra:
                return None

            if not InfrastructurePermissions.can_update_infrastructure(infra, user_id):
                raise PermissionError("Only the infrastructure owner can update it")

        if infra.exited_at is not None:
            raise ValueError("This infrastructure has exited and can no longer be updated.")

        if 'compute_type' in update_data:
            raise ValueError("compute_type is immutable after creation.")

        update_fields = []

        if 'name' in update_data:
            infra.name = update_data['name']
            update_fields.append('name')
        
        if 'max_cpu' in update_data or 'max_memory' in update_data:
            new_cpu = (
                validate_infra_resource_ceiling(update_data['max_cpu'], field_name="max_cpu")
                if 'max_cpu' in update_data else infra.max_cpu
            )
            new_mem = (
                validate_infra_resource_ceiling(update_data['max_memory'], field_name="max_memory")
                if 'max_memory' in update_data else infra.max_memory
            )

            infra.max_cpu = new_cpu
            infra.max_memory = new_mem
            update_fields.extend(['max_cpu', 'max_memory'])

        if 'code' in update_data:
            if infra.is_cloud_authenticated:
                raise ValueError("Account ID cannot be changed after onboarding.")
            infra.code = adapter_for(infra.cloud_provider).normalize_code(update_data['code'])
            update_fields.append('code')
        
        if update_fields:
            infra.save(update_fields=update_fields)
            
            from django.db import transaction
            correlation_id = str(uuid.uuid4())
            
            def publish_event():
                from api.messaging.producer.producer import infra_producer
                infra_producer.publish_infrastructure_updated(
                    user_id=infra.user_id,
                    infra_id=infra.id,
                    name=infra.name,
                    max_cpu=infra.max_cpu,
                    max_memory=infra.max_memory,
                    correlation_id=correlation_id
                )
            
            transaction.on_commit(publish_event)
        
        return InfrastructureSerializer.serialize_instance(infra)
