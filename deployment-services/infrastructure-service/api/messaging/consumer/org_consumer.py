import logging
import threading
import time

from api.common.envs.application import app_config
from api.repositories.organization import OrganizationRepository
from api.services.org_permissions import OrgPermissions
from django.conf import settings
from django.db import connection
from django.db.utils import OperationalError, ProgrammingError
from shared.messaging.org_events import OrgEventConsumer as SharedOrgEventConsumer

logger = logging.getLogger(__name__)


class OrgEventConsumer(SharedOrgEventConsumer):
    QUEUE_NAME = "infrastructure-service.org-events"
    repository_class = OrganizationRepository
    permissions = OrgPermissions

    def __init__(self):
        super().__init__(app_config.rabbitmq_url)


def _wait_for_db(max_wait: int = 60, interval: int = 3) -> bool:
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        try:
            connection.ensure_connection()
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM api_user LIMIT 1")
            return True
        except (OperationalError, ProgrammingError):
            time.sleep(interval)
        finally:
            connection.close()
    return False


def start_org_event_consumer():
    if not settings.ORGS_ENABLED:
        logger.info("ORGS_ENABLED is False — org.events consumer not started")
        return

    def _run():
        try:
            if not _wait_for_db():
                return
            logger.info("Initializing Infrastructure Service OrgEventConsumer…")
            OrgEventConsumer().start()
        except Exception:
            logger.exception("Infrastructure Service OrgEventConsumer crashed")

    threading.Thread(target=_run, name="InfraOrgConsumer", daemon=True).start()
