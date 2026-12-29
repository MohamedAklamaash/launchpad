import hashlib

from api.common.naming import app_slug

MAX_SLUG = 36


def _digest(application) -> str:
    return hashlib.sha256(f"{application.infrastructure_id}:{application.id}".encode()).hexdigest()[:8]


def cron_resource_name(application) -> str:
    """Name of the schedule, its schedule group and its IAM role: one exact name per cron app."""
    return f"lp-cron-{app_slug(application.name)[:MAX_SLUG]}-{_digest(application)}"


def job_container_name(application) -> str:
    return f"lp-job-{app_slug(application.name)[:MAX_SLUG]}-{_digest(application)}"
