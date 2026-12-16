import logging
import uuid

from api.cloud_providers.aws.iam_precheck import (
    PolicyRefreshRequired,
    precheck_database_create,
)
from api.cloud_providers.registry import adapter_for
from api.common.envs.application import app_config
from api.models.database import Database
from api.models.environment import Environment
from api.repositories.infrastructure import InfrastructureRepository
from api.services.infra_queue import InfraQueue
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from api.services.policy_errors import PolicyRefreshRequiredError
from api.validators import validate_database_name
from django.conf import settings
from django.db import transaction
from shared import kill_switch
from shared.mode import is_dev_mode

logger = logging.getLogger(__name__)

__all__ = ["DatabaseService", "InfrastructureExitedError", "PolicyRefreshRequiredError"]


class InfrastructureExitedError(Exception):
    pass


def _require_valid_uuid(value, not_found_message):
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
        kill_switch.require_running()
        env, infra = self._get_environment_or_raise(user_id, infra_id, actor, Capability.DATABASES)
        self._require_owner(user_id, infra)

        if infra.exited_at is not None:
            raise InfrastructureExitedError("This infrastructure has exited and can no longer create databases.")

        if env.status != 'ACTIVE':
            raise ValueError(f"Environment must be ACTIVE to create a database (currently {env.status})")

        adapter = adapter_for(infra.cloud_provider)
        refusal = adapter.database_refusal(infra, data.get('engine'))
        if refusal:
            raise ValueError(refusal)

        name = str(data.get('name', '')).strip()
        validate_database_name(name)

        engine = data.get('engine')
        options = adapter.database_options(engine)
        if options is None:
            raise ValueError(f"Unsupported engine: {engine}")
        engine_versions, instance_classes = options

        engine_version = data.get('engine_version')
        if engine_version not in engine_versions:
            raise ValueError(f"Unsupported engine_version for {engine}: {engine_version}")

        instance_class = data.get('instance_class')
        if instance_class not in instance_classes:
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

        demo_outside_dev = bool(infra.is_mock) and not is_dev_mode(app_config.mode)
        if db.status == 'DELETED':
            raise ValueError("Database is already deleted")
        if db.status == 'DELETING' and not demo_outside_dev:
            raise ValueError("Database delete is already in progress")
        if confirm_name != db.name:
            raise ValueError("confirm_name does not match the database name")

        if demo_outside_dev:
            db.status = 'DELETED'
            db.save(update_fields=['status', 'updated_at'])
            logger.warning(f"Database {db.id} on demo infra {infra_id} removed: it never existed in AWS")
            return db

        with transaction.atomic():
            db.status = 'DELETING'
            db.save(update_fields=['status', 'updated_at'])
            transaction.on_commit(lambda: InfraQueue.enqueue_provision(str(infra_id)))

        logger.info(f"Database {db.id} queued for deletion on infra {infra_id}")
        return db
