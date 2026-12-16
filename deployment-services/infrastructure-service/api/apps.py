import logging
import os
import sys
import time

from django.apps import AppConfig
from shared.management_commands import amqp_consumers_enabled, is_non_serving_command

logger = logging.getLogger(__name__)


def _wait_for_db(max_wait: int = 60, interval: int = 3) -> bool:
    from django.db import connections
    from django.db.utils import OperationalError, ProgrammingError

    deadline = time.monotonic() + max_wait
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        try:
            conn = connections["default"]
            conn.ensure_connection()
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1 FROM api_user LIMIT 1")
            logger.info(f"DB ready after {attempt} attempt(s)")
            return True
        except (OperationalError, ProgrammingError) as exc:
            logger.info(
                f"DB not ready yet (attempt {attempt}): {exc}. "
                f"Retrying in {interval}s…"
            )
            time.sleep(interval)
        except Exception as exc:
            logger.warning(f"Unexpected error waiting for DB: {exc}")
            time.sleep(interval)
        finally:
            conn.close()

    logger.error(
        f"DB did not become ready within {max_wait}s; the consumer supervisor retries. "
        "Check that migrations ran."
    )
    return False

        

        

class ApiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "api"

    def ready(self):
        from api.common.envs.application import app_config
        from shared.mode import enforce_dev_mode_safety
        enforce_dev_mode_safety(app_config.mode, "infrastructure-service", logger)

        if app_config.is_dns_writer:
            logger.info("infrastructure-service booting as dns_writer — starting no consumer threads")
            return

        from api.services.org_flag_guard import enforce_flag_off_safety
        enforce_flag_off_safety()

        if is_non_serving_command(sys.argv):
            return

        if not amqp_consumers_enabled():
            logger.info("AMQP_CONSUMERS_ENABLED is off — this process starts no consumer threads")
            return

        if os.environ.get("RUN_MAIN") != "true" and "runserver" in sys.argv:
            return

        from api.common.envs.application import app_config
        from api.messaging.consumer.application_consumer import ApplicationEventConsumer
        from api.messaging.consumer.consumer import AuthEventConsumer
        from api.messaging.consumer.org_consumer import start_org_event_consumer
        from shared.messaging.consumer_supervisor import start_supervised

        start_supervised("InfraAuthConsumer", lambda: _wait_for_db() and AuthEventConsumer().start())
        start_supervised(
            "InfraAppConsumer",
            lambda: _wait_for_db() and ApplicationEventConsumer(app_config.rabbitmq_url).start(),
        )
        start_org_event_consumer()
        logger.info("Infrastructure Service messaging thread scheduled.")
