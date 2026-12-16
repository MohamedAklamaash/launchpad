import logging
import time

from django.core.management.base import BaseCommand
from django.db import connection

logger = logging.getLogger(__name__)


def _wait_for_db(max_wait=60, interval=3):
    from django.db.utils import OperationalError, ProgrammingError
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        try:
            connection.ensure_connection()
            with connection.cursor() as c:
                c.execute("SELECT 1 FROM api_user LIMIT 1")
            return True
        except (OperationalError, ProgrammingError):
            time.sleep(interval)
        finally:
            connection.close()
    return False


def _consumer_classes():
    from django.conf import settings

    from api.messaging.consumer.infrastructure import InfraEventConsumer
    from api.messaging.consumer.user import AuthEventConsumer

    classes = {"AuthEventConsumer": AuthEventConsumer, "InfraEventConsumer": InfraEventConsumer}
    if settings.ORGS_ENABLED:
        from api.messaging.consumer.org_events import OrgEventConsumer
        classes["OrgEventConsumer"] = OrgEventConsumer
    else:
        logger.info("ORGS_ENABLED is False — org.events consumer not started")
    return classes


class Command(BaseCommand):
    help = 'Run payment service RabbitMQ consumers'

    def handle(self, *args, **options):
        from shared.messaging.consumer_supervisor import start_supervised

        if not _wait_for_db():
            self.stderr.write('DB not ready, aborting')
            return

        threads = [
            start_supervised(name, lambda consumer_class=consumer_class: consumer_class().start())
            for name, consumer_class in _consumer_classes().items()
        ]

        logger.info("Payment service consumers running")
        try:
            for t in threads:
                t.join()
        except KeyboardInterrupt:
            logger.info("Shutting down")
