import logging
import uuid

from api.cloud_providers.aws.iam_precheck import (
    PolicyRefreshRequired,
    precheck_database_create,
)
from api.models.database import Database
from api.models.environment import Environment
from api.repositories.infrastructure import InfrastructureRepository
from api.services.infra_queue import InfraQueue
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from api.services.policy_errors import PolicyRefreshRequiredError
from api.validators import validate_database_name
from django.conf import settings
from django.db import transaction
from shared.enums.orchestrator import ComputeType

logger = logging.getLogger(__name__)

__all__ = ["DatabaseService", "InfrastructureExitedError", "PolicyRefreshRequiredError"]


class InfrastructureExitedError(Exception):
    pass


def _require_valid_uuid(value, not_found_message):
    # A malformed id reaching filter(id=...)/get(id=...) on a UUIDField raises
    # django.core.exceptions.ValidationError — not a ValueError — and would escape
    # the view's error mapping as a 500.
    try:
        uuid.UUID(str(value))
    except ValueError:
        raise LookupError(not_found_message)


class DatabaseService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()

    def _get_environment_or_raise(self, user_id, infra_id, actor=None, capability=Capability.VIEW):
        _require_valid_uuid(infra_id, "Infrastructure not found")
        if orgs_enabled():
            infra = get_infra_with_capability(actor, infra_id, capability)
        else:
            # Owner-OR-invited resolution closes the cross-tenant IDOR path: an infra_id must
            # resolve through the same predicate infrastructure-service uses everywhere else,
            # never a bare Environment/Database lookup by id. Invited members may still view
            # (list/get) — write operations enforce owner-only themselves, below.
            infra = self.infra_repo.get_by_id(user_id, infra_id)
            if not infra:
                raise LookupError("Infrastructure not found")
        try:
            env = Environment.objects.get(infrastructure_id=infra.id)
        except Environment.DoesNotExist:
            raise LookupError("Environment not found")
        return env, infra

    def _require_owner(self, user_id, infra):
        if orgs_enabled():
            return
        if str(infra.user_id) != str(user_id):
            raise PermissionError("Only the infrastructure owner can manage its databases")

    @staticmethod
    def _require_database_in_infra_org(db, infra):
        """A Database has no owner of its own; its org is its infrastructure's. A row whose
        own column is NULL or disagrees is treated as missing rather than guessed at."""
        if orgs_enabled() and db.organization_id != infra.organization_id:
            logger.error(
                "org authz: database %s organization_id %s disagrees with infrastructure %s (%s); refusing access",
                db.id, db.organization_id, infra.id, infra.organization_id,
            )
            raise LookupError("Database not found")

    def list_databases(self, user_id, infra_id, actor=None):
        env, infra = self._get_environment_or_raise(user_id, infra_id, actor)
        dbs = Database.objects.filter(environment=env).exclude(status='DELETED').order_by('-created_at')
        if orgs_enabled():
            dbs = dbs.filter(organization_id=infra.organization_id)
        return dbs

    def get_database(self, user_id, infra_id, database_id, actor=None):
        env, infra = self._get_environment_or_raise(user_id, infra_id, actor)
        _require_valid_uuid(database_id, "Database not found")
        try:
            db = Database.objects.get(id=database_id, environment=env)
        except Database.DoesNotExist:
            raise LookupError("Database not found")
        self._require_database_in_infra_org(db, infra)
        return db

    def create_database(self, user_id, infra_id, data: dict, actor=None) -> Database:
        env, infra = self._get_environment_or_raise(user_id, infra_id, actor, Capability.DATABASES)
        self._require_owner(user_id, infra)

        if infra.exited_at is not None:
            raise InfrastructureExitedError("This infrastructure has exited and can no longer create databases.")

        if env.status != 'ACTIVE':
            raise ValueError(f"Environment must be ACTIVE to create a database (currently {env.status})")

        # Managed databases are ECS-only for now. The EKS config builder emits no database
        # module, and credential injection is ECS `secrets`/`valueFrom` — an EKS app has no
        # path to the secret. Refuse up front rather than leaving a row that can never
        # reconcile (and, once the EKS builder grows a database module, a billed instance
        # nothing can reach).
        if infra.compute_type != ComputeType.ECS_FARGATE:
            raise ValueError(
                "Managed databases are only available on ecs_fargate infrastructures. "
                f"This infrastructure uses {infra.compute_type}."
            )

        name = str(data.get('name', '')).strip()
        validate_database_name(name)

        engine = data.get('engine')
        if engine not in settings.DATABASE_ENGINE_VERSIONS:
            raise ValueError(f"Unsupported engine: {engine}")

        engine_version = data.get('engine_version')
        if engine_version not in settings.DATABASE_ENGINE_VERSIONS[engine]:
            raise ValueError(f"Unsupported engine_version for {engine}: {engine_version}")

        instance_class = data.get('instance_class')
        if instance_class not in settings.DATABASE_INSTANCE_CLASSES[engine]:
            raise ValueError(f"Unsupported instance_class for {engine}: {instance_class}")

        allocated_storage = None
        if engine != 'redis':
            try:
                allocated_storage = int(data.get('allocated_storage'))
            except (TypeError, ValueError):
                raise ValueError("allocated_storage is required and must be an integer (GB)")
            if not (settings.DATABASE_MIN_STORAGE_GB <= allocated_storage <= settings.DATABASE_MAX_STORAGE_GB):
                raise ValueError(
                    f"allocated_storage must be between {settings.DATABASE_MIN_STORAGE_GB} and "
                    f"{settings.DATABASE_MAX_STORAGE_GB} GB"
                )

        if Database.objects.filter(environment=env, name=name).exclude(status='DELETED').exists():
            raise ValueError(f"A database named '{name}' already exists in this environment")

        live_count = Database.objects.filter(environment=env).exclude(status='DELETED').count()
        if live_count >= settings.MAX_DATABASES_PER_INFRA:
            raise ValueError(f"Database quota reached ({settings.MAX_DATABASES_PER_INFRA} per infrastructure)")

        try:
            precheck_database_create(infra, engine)
        except PolicyRefreshRequired as e:
            raise PolicyRefreshRequiredError(
                "Launchpad's IAM role in your AWS account is missing permissions for this "
                "operation. Re-run the refresh policy script and try again.",
                denied_actions=e.denied_actions,
            )

        with transaction.atomic():
            db = Database.objects.create(
                environment=env, name=name, engine=engine, engine_version=engine_version,
                instance_class=instance_class, allocated_storage=allocated_storage, status='PENDING',
                organization_id=infra.organization_id,
            )
            transaction.on_commit(lambda: InfraQueue.enqueue_provision(str(infra_id)))

        logger.info(f"Database {db.id} ({name}/{engine}) queued for infra {infra_id}")
        return db

    def delete_database(self, user_id, infra_id, database_id, confirm_name: str, actor=None):
        env, infra = self._get_environment_or_raise(user_id, infra_id, actor, Capability.DATABASES)
        self._require_owner(user_id, infra)
        _require_valid_uuid(database_id, "Database not found")
        try:
            db = Database.objects.get(id=database_id, environment=env)
        except Database.DoesNotExist:
            raise LookupError("Database not found")
        self._require_database_in_infra_org(db, infra)

        if db.status == 'DELETED':
            raise ValueError("Database is already deleted")
        if db.status == 'DELETING':
            raise ValueError("Database delete is already in progress")
        if confirm_name != db.name:
            raise ValueError("confirm_name does not match the database name")

        with transaction.atomic():
            db.status = 'DELETING'
            db.save(update_fields=['status', 'updated_at'])
            transaction.on_commit(lambda: InfraQueue.enqueue_provision(str(infra_id)))

        logger.info(f"Database {db.id} queued for deletion on infra {infra_id}")
        return db
