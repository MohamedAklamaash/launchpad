import logging
import os
import sys
import threading
import time

# import getpass
# from crontab import CronTab
from django.apps import AppConfig
from shared.management_commands import is_non_serving_command

logger = logging.getLogger(__name__)


def _wait_for_db(max_wait: int = 60, interval: int = 3) -> bool:
    """
    Block until the DB is accessible and migrations have been applied.
    Returns True when ready, False if timed out.
    """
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
        f"DB did not become ready within {max_wait}s — consumers will NOT start. "
        "Run migrations and restart the service."
    )
    return False

# def setup_cron_job():
#     """Sets up the automated cron job when the app starts."""
#     try:
#         current_user = getpass.getuser()
#         cron = CronTab(user=current_user)
        

        
#         cron.write()
#         logger.info("Successfully configured automated cron job for Compute Optimizer.")
#     except Exception as e:
#         logger.error(f"Failed to setup cron job: {e}")



class ApiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "api"

    def ready(self):
        """Start RabbitMQ consumers when the server starts."""
        from api.common.envs.application import app_config
        from shared.mode import enforce_dev_mode_safety
        enforce_dev_mode_safety(app_config.mode, "infrastructure-service", logger)

        if app_config.is_dns_writer:
            # The dns_writer role starts no consumer threads here — its own management
            # command (run_dns_writer) owns its single dedicated reconcile-queue consumer.
            # Django calls AppConfig.ready() for every management command, not just
            # runserver, so this must be checked before the runserver-only early return
            # below or `manage.py run_dns_writer` would also spin up the auth/application
            # consumers this role must never run.
            logger.info("infrastructure-service booting as dns_writer — starting no consumer threads")
            return

        from api.services.org_flag_guard import enforce_flag_off_safety
        enforce_flag_off_safety()

        if is_non_serving_command(sys.argv):
            return

        if os.environ.get("RUN_MAIN") != "true" and "runserver" in sys.argv:
            return

        from api.common.envs.application import app_config
        from api.messaging.consumer.application_consumer import (
            start_application_event_consumer,
        )
        from api.messaging.consumer.consumer import AuthEventConsumer
        from api.messaging.consumer.org_consumer import start_org_event_consumer

        def start_auth_consumer():
            # Small delay to ensure the main thread has completed app initialization,
            time.sleep(2)
            try:
                if not _wait_for_db():
                    return
                logger.info("Initializing Infrastructure Service AuthEventConsumer…")
                AuthEventConsumer().start()
            except Exception:
                logger.exception("Infrastructure Service AuthEventConsumer crashed")

        def start_app_consumer():
            time.sleep(2)
            try:
                if not _wait_for_db():
                    return
                logger.info("Initializing Infrastructure Service ApplicationEventConsumer…")
                start_application_event_consumer(app_config.rabbitmq_url)
            except Exception:
                logger.exception("Infrastructure Service ApplicationEventConsumer crashed")

        threading.Thread(target=start_auth_consumer, name="InfraAuthConsumer", daemon=True).start()
        threading.Thread(target=start_app_consumer, name="InfraAppConsumer", daemon=True).start()
        start_org_event_consumer()
        logger.info("Infrastructure Service messaging thread scheduled.")

        # Automatically setup the cron job for Rightsizing Enforcement
        # setup_cron_job()
