import logging
import uuid

import redis
from django.conf import settings
from shared.enums.org_role import OrgRole
from shared.errors.failure_hints import explain_failure_or_generic
from shared.messaging.notification_queue import (
    enqueue_infra_notification,
    notification_redis,
)

from api.models.application import Application
from api.models.membership import Membership
from api.models.user import User

logger = logging.getLogger(__name__)

DEPLOY_FAILURE = "deploy_failure"
APP_UNHEALTHY = "app_unhealthy"
APP_RECOVERED = "app_recovered"
CRON_FAILURE = "cron_failed"

COOLDOWN_SECONDS = {
    DEPLOY_FAILURE: 15 * 60,
    APP_UNHEALTHY: 60 * 60,
    APP_RECOVERED: 60 * 60,
    CRON_FAILURE: 15 * 60,
}
USER_WINDOW_SECONDS = 3600
USER_MAX_PER_WINDOW = 6
ACCOUNT_NAMESPACE = uuid.UUID("fedc231c-616e-4c0c-a2a8-bfb9491b9bd1")
ALERT_ROLES = (OrgRole.OWNER.value, OrgRole.ADMIN.value)

_state_redis = None
_queue_redis = None


def _dedupe_redis():
    global _state_redis
    if _state_redis is None:
        _state_redis = redis.Redis(
            host=settings.REDIS_HOST, port=settings.REDIS_PORT, password=settings.REDIS_PASSWORD,
            db=settings.REDIS_DB, decode_responses=True, socket_timeout=2, socket_connect_timeout=2,
        )
    return _state_redis


def _queue():
    global _queue_redis
    if _queue_redis is None:
        _queue_redis = notification_redis()
    return _queue_redis


def account_id_for_email(email: str) -> uuid.UUID:
    return uuid.uuid5(ACCOUNT_NAMESPACE, email.strip().lower())


def alert_recipients(app: Application) -> list[User]:
    if not settings.ORGS_ENABLED:
        return [app.user] if app.user.is_active else []
    allowed = set(
        Membership.objects.active()
        .filter(organization_id=app.organization_id, role__in=ALERT_ROLES)
        .values_list("account_id", flat=True)
    )
    if not allowed:
        return []
    users = User.objects.filter(is_active=True).only("id", "email", "user_name")
    recipients = [u for u in users.iterator() if account_id_for_email(u.email) in allowed]
    if not recipients:
        logger.warning("No user matches the owner or admin memberships of organization %s", app.organization_id)
    return recipients


def _cooldown_acquired(app: Application, event: str) -> bool:
    key = f"app_alert:{app.id}:{event}"
    return bool(_dedupe_redis().set(key, "1", nx=True, ex=COOLDOWN_SECONDS[event]))


def _user_within_cap(user_id) -> bool:
    key = f"app_alert_user:{user_id}"
    r = _dedupe_redis()
    count = r.incr(key)
    if count == 1:
        r.expire(key, USER_WINDOW_SECONDS)
    return count <= USER_MAX_PER_WINDOW


def _fix_for(app: Application, event: str, error: str | None) -> dict | None:
    if event != DEPLOY_FAILURE:
        return None
    hint = explain_failure_or_generic(error, app.infrastructure.cloud_provider, deployment_id=str(app.build_id or app.id))
    return {"reason": hint["reason"], "steps": hint["steps"]} if hint else None


def send_app_alert(app: Application, event: str, error: str | None = None) -> bool:
    """True when at least one email was queued. Never raises: an alert must not break a deploy or a probe."""
    if not app.alerts_enabled:
        return False
    try:
        if not _cooldown_acquired(app, event):
            logger.info("app alert %s for %s suppressed by cooldown", event, app.id)
            return False
        sent = 0
        fix = _fix_for(app, event, error)
        for user in alert_recipients(app):
            if not _user_within_cap(user.id):
                logger.info("app alert %s for %s skipped for a user over the hourly cap", event, app.id)
                continue
            enqueue_infra_notification(_queue(), {
                "user_id": str(user.id),
                "email": user.email,
                "user_name": user.user_name,
                "infra_id": str(app.infrastructure_id),
                "infra_name": app.infrastructure.name,
                "app_id": str(app.id),
                "app_name": app.name,
                "event": event,
                "error": error,
                "fix": fix,
            })
            sent += 1
        return sent > 0
    except Exception:
        logger.exception("Failed to queue %s alert for application %s", event, app.id)
        return False
