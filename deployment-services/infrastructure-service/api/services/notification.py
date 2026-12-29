import logging

from shared.messaging.notification_queue import (
    enqueue_infra_notification,
    notification_redis,
)

logger = logging.getLogger(__name__)

_redis_client = None


def _get_redis():
    global _redis_client
    if _redis_client is None:
        _redis_client = notification_redis()
    return _redis_client


def _resolve_recipient(user_id: str) -> tuple[str, str] | None:
    try:
        from api.models.user import User
        user = User.objects.get(id=user_id)
        return user.email, user.user_name
    except Exception as e:
        logger.warning(f"Could not resolve user {user_id}: {e}")
    return None


def _enqueue(user_id: str, email: str, user_name: str, infra_id: str, infra_name: str,
             event: str, error: str | None = None, database_name: str | None = None,
             manual_step_url: str | None = None):
    try:
        job_id = enqueue_infra_notification(_get_redis(), {
            "user_id": user_id,
            "email": email,
            "user_name": user_name,
            "infra_id": infra_id,
            "infra_name": infra_name,
            "event": event,
            "error": error,
            "database_name": database_name,
            "manual_step_url": manual_step_url,
        })
        logger.info(f"Enqueued infra notification job {job_id} for event={event} to {email}")
    except Exception as e:
        logger.error(f"Failed to enqueue notification for event={event}: {e}")


def _notify(event: str, user_id: str, infra_id: str, infra_name: str, error: str | None = None,
            database_name: str | None = None, manual_step_url: str | None = None):
    recipient = _resolve_recipient(user_id)
    if not recipient:
        logger.warning("No recipient found, skipping notification")
        return
    email, user_name = recipient
    _enqueue(user_id, email, user_name, infra_id, infra_name, event, error, database_name, manual_step_url)


class NotificationService:
    @staticmethod
    def send_provision_success(user_id: str, infra_id: str, infra_name: str):
        _notify("provision_success", user_id, infra_id, infra_name)

    @staticmethod
    def send_provision_failure(user_id: str, infra_id: str, infra_name: str, error: str):
        _notify("provision_failure", user_id, infra_id, infra_name, error)

    @staticmethod
    def send_destroy_success(user_id: str, infra_id: str, infra_name: str, manual_step_url: str | None = None):
        _notify("destroy_success", user_id, infra_id, infra_name, manual_step_url=manual_step_url)

    @staticmethod
    def send_ttl_warning(user_id: str, infra_id: str, infra_name: str):
        _notify("ttl_warning", user_id, infra_id, infra_name)

    @staticmethod
    def send_destroy_failure(user_id: str, infra_id: str, infra_name: str, error: str):
        _notify("destroy_failure", user_id, infra_id, infra_name, error)

    @staticmethod
    def send_database_create_success(user_id: str, infra_id: str, infra_name: str, database_name: str):
        _notify("database_create_success", user_id, infra_id, infra_name, database_name=database_name)

    @staticmethod
    def send_database_create_failure(user_id: str, infra_id: str, infra_name: str, error: str, database_name: str):
        _notify("database_create_failure", user_id, infra_id, infra_name, error, database_name=database_name)

    @staticmethod
    def send_database_delete_success(user_id: str, infra_id: str, infra_name: str, database_name: str):
        _notify("database_delete_success", user_id, infra_id, infra_name, database_name=database_name)

    @staticmethod
    def send_database_delete_failure(user_id: str, infra_id: str, infra_name: str, error: str, database_name: str):
        _notify("database_delete_failure", user_id, infra_id, infra_name, error, database_name=database_name)
