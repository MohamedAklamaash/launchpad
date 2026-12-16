"""Trial mode: an infrastructure that deletes itself (every trace, through the normal deletion run)
after N hours unless someone extends it. Off by default; set per infrastructure at create or later,
or per organization as the default for new ones. Warning emails go out before it fires."""
import logging
from datetime import timedelta

from api.models.infrastructure import Infrastructure
from api.models.org_teardown_policy import OrgTeardownPolicy
from api.services.notification import NotificationService
from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("audit.ttl")

MAX_TTL_HOURS = 24 * 30


def warning_hours() -> tuple:
    return tuple(sorted(getattr(settings, "TTL_WARNING_HOURS", (24, 1)), reverse=True))


def parse_hours(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        hours = int(value)
    except (TypeError, ValueError):
        raise ValueError("ttl_hours must be a whole number of hours") from None
    if not 1 <= hours <= MAX_TTL_HOURS:
        raise ValueError(f"ttl_hours must be between 1 and {MAX_TTL_HOURS}")
    return hours


def org_default_hours(organization_id) -> int | None:
    if not organization_id:
        return None
    policy = OrgTeardownPolicy.objects.filter(organization_id=organization_id).first()
    return policy.default_ttl_hours if policy else None


def set_org_default(organization_id, hours: int | None, by) -> dict:
    OrgTeardownPolicy.objects.update_or_create(
        organization_id=organization_id, defaults={"default_ttl_hours": hours, "updated_by": by},
    )
    audit_logger.info("org ttl default set", extra={"organization_id": str(organization_id), "hours": hours, "by": str(by)})
    return {"organization_id": str(organization_id), "default_ttl_hours": hours}


def set_ttl(infra: Infrastructure, hours: int | None) -> dict:
    """Enable, extend (from now) or clear the trial timer. Warnings start over."""
    infra.expires_at = timezone.now() + timedelta(hours=hours) if hours else None
    infra.ttl_warnings_sent = []
    infra.save(update_fields=["expires_at", "ttl_warnings_sent"])
    audit_logger.info("ttl set", extra={"infrastructure_id": str(infra.id), "hours": hours})
    return ttl_state(infra)


OFF = 0


def parse_create_hours(value) -> int | None:
    """On create: absent/null = the organization's default, 0 = explicitly off, else 1-720."""
    if value in (0, "0"):
        return OFF
    return parse_hours(value)


def apply_on_create(infra: Infrastructure, requested_hours: int | None) -> None:
    if requested_hours == OFF:
        return
    hours = requested_hours if requested_hours is not None else org_default_hours(infra.organization_id)
    if hours:
        set_ttl(infra, hours)


def extend_ttl(infra: Infrastructure, hours: int) -> dict:
    """Add hours to the remaining time (capped at MAX_TTL_HOURS from now). Warnings start over."""
    now = timezone.now()
    start = max(infra.expires_at or now, now)
    infra.expires_at = min(start + timedelta(hours=hours), now + timedelta(hours=MAX_TTL_HOURS))
    infra.ttl_warnings_sent = []
    infra.save(update_fields=["expires_at", "ttl_warnings_sent"])
    audit_logger.info("ttl extended", extra={"infrastructure_id": str(infra.id), "hours": hours})
    return ttl_state(infra)


def ttl_state(infra: Infrastructure) -> dict:
    return {
        "expires_at": infra.expires_at.isoformat() if infra.expires_at else None,
        "warnings_sent": list(infra.ttl_warnings_sent or []),
    }


def _due_warning(infra, now) -> int | None:
    left = infra.expires_at - now
    sent = set(infra.ttl_warnings_sent or [])
    due = [h for h in warning_hours() if left <= timedelta(hours=h) and h not in sent]
    return min(due) if due else None


HUMAN_STEP_STATUSES = ("policy_refresh_required", "customer_action_required")


def _never_onboarded(infra) -> bool:
    env = infra.environments.first()
    return not infra.is_cloud_authenticated and (
        env is None or (env.status in ("PENDING", "ERROR") and env.first_activated_at is None)
    )


def _delete_never_onboarded(infra) -> None:
    """Nothing reached the cloud: drop the rows, as DELETE /infrastructures/{id} does."""
    from api.models.environment import Environment
    from api.services.platform_dns.teardown import has_live_dns_state

    infra_id, user_id = str(infra.id), infra.user_id
    if has_live_dns_state(infra_id):
        raise ValueError("platform DNS records are still live")
    with transaction.atomic():
        Environment.objects.filter(infrastructure_id=infra_id).delete()
        infra.delete()
    try:
        from api.messaging.producer.producer import infra_producer
        infra_producer.publish_infrastructure_deleted(user_id=user_id, infra_id=infra_id)
    except Exception:
        logger.exception("ttl: failed to publish infrastructure.deleted for %s", infra_id)


def _retry_blocked(infra, now) -> str | None:
    """A failed TTL run is not restarted every tick: never while it waits on a person (policy refresh,
    the customer's removal script), otherwise only after TTL_RETRY_AFTER_HOURS. Each failure
    already emailed the owner."""
    from api.models.nuke_run import NukeRun

    run = NukeRun.objects.filter(infrastructure_id=infra.id).order_by("-created_at").first()
    if run is None or run.status != "FAILED":
        return None
    if any(step.get("status") in HUMAN_STEP_STATUSES for step in run.steps or []):
        return "waiting for the customer"
    retry_after = timedelta(hours=getattr(settings, "TTL_RETRY_AFTER_HOURS", 6))
    if run.finished_at and now - run.finished_at < retry_after:
        return "backing off after a failed run"
    return None


def sweep(now=None) -> dict:
    """Run by the infrastructure worker on an interval (one worker at a time, Redis lock)."""
    from api.services.nuke_service import NukeService

    now = now or timezone.now()
    warned, started = [], []
    candidates = Infrastructure.objects.filter(expires_at__isnull=False, exited_at__isnull=True)
    for infra in candidates:
        if infra.expires_at <= now:
            infra_id = str(infra.id)
            if _never_onboarded(infra):
                try:
                    _delete_never_onboarded(infra)
                    started.append(infra_id)
                    audit_logger.warning("ttl expired: never onboarded, rows deleted", extra={"infrastructure_id": infra_id})
                except ValueError as e:
                    logger.info("ttl expired for %s but rows kept: %s", infra_id, e)
                continue
            blocked = _retry_blocked(infra, now)
            if blocked:
                logger.info("ttl expired for %s; not restarting the deletion: %s", infra.id, blocked)
                continue
            try:
                NukeService().begin(infra, infra.user_id, reason="ttl_expired")
                started.append(str(infra.id))
                audit_logger.warning("ttl expired: deletion started", extra={"infrastructure_id": str(infra.id)})
            except ValueError as e:
                # Already deleting, an operation in flight, or no real teardown for this provider:
                # tried again next tick; the run (or its refusal) is visible on the dashboard.
                logger.info("ttl expired for %s but deletion not started: %s", infra.id, e)
            continue
        hours = _due_warning(infra, now)
        if hours is None:
            continue
        with transaction.atomic():
            locked = Infrastructure.objects.select_for_update().get(id=infra.id)
            if hours in (locked.ttl_warnings_sent or []):
                continue
            locked.ttl_warnings_sent = [*(locked.ttl_warnings_sent or []), hours]
            locked.save(update_fields=["ttl_warnings_sent"])
        try:
            NotificationService.send_ttl_warning(str(infra.user_id), str(infra.id), infra.name)
        except Exception:
            logger.exception("ttl warning email failed for %s", infra.id)
        warned.append(str(infra.id))
    return {"warned": warned, "started": started}
