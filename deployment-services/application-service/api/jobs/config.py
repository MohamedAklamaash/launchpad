from api.jobs import cron
from django.conf import settings
from shared.cloud_catalog import BACKGROUND_KINDS, CRON, WEB, app_kinds

CONCURRENCY_POLICIES = ("forbid", "replace")
DEFAULT_TIMEZONE = "UTC"
DEFAULT_TIMEOUT_SECONDS = 3600
MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS = 60, 86400
MAX_RETRIES = 5
MAX_COMMAND_LENGTH = 255
JOB_INPUT_FIELDS = (
    "kind", "start_command", "schedule", "timezone", "concurrency_policy", "timeout_seconds", "retries",
)


class JobConfigError(ValueError):
    pass


def jobs_enabled() -> bool:
    return bool(settings.BACKGROUND_JOBS_ENABLED)


def require_kind_available(kind, compute_type) -> None:
    if kind == WEB:
        return
    if not jobs_enabled():
        raise JobConfigError("Background workers and cron jobs are not enabled on this deployment")
    if kind not in app_kinds(compute_type):
        label = "Cron jobs" if kind == CRON else "Background workers"
        raise JobConfigError(f"{label} are not available on this target yet")


def _bounded_int(value, field, low, high, default):
    if value in (None, ""):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise JobConfigError(f"{field} must be a whole number") from None
    if isinstance(value, bool) or not low <= number <= high:
        raise JobConfigError(f"{field} must be between {low} and {high}")
    return number


def cron_config(data) -> dict:
    schedule = str(data.get("schedule") or "").strip()
    if not schedule:
        raise JobConfigError("schedule is required for a cron job")
    timezone_name = str(data.get("timezone") or DEFAULT_TIMEZONE).strip()
    try:
        normalized = cron.parse(schedule).expression
        cron.zone(timezone_name)
    except cron.CronError as e:
        raise JobConfigError(str(e)) from None
    policy = str(data.get("concurrency_policy") or CONCURRENCY_POLICIES[0]).lower()
    if policy not in CONCURRENCY_POLICIES:
        raise JobConfigError(f"concurrency_policy must be one of: {', '.join(CONCURRENCY_POLICIES)}")
    return {
        "schedule": normalized,
        "timezone": timezone_name,
        "concurrency_policy": policy,
        "timeout_seconds": _bounded_int(
            data.get("timeout_seconds"), "timeout_seconds", MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS,
            DEFAULT_TIMEOUT_SECONDS,
        ),
        "retries": _bounded_int(data.get("retries"), "retries", 0, MAX_RETRIES, 0),
    }


def job_fields_from(data, compute_type) -> dict:
    """The Application columns a create payload sets for its kind: `kind`, `start_command` and
    `job_config`. A web app keeps the defaults."""
    kind = str(data.get("kind") or WEB).lower()
    if kind != WEB and kind not in BACKGROUND_KINDS:
        raise JobConfigError("kind must be one of: web, worker, cron")
    require_kind_available(kind, compute_type)
    command = str(data.get("start_command") or "").strip()
    if len(command) > MAX_COMMAND_LENGTH:
        raise JobConfigError(f"start_command must be at most {MAX_COMMAND_LENGTH} characters")
    config = cron_config(data) if kind == CRON else {}
    return {"kind": kind, "start_command": (command or None) if kind != WEB else None, "job_config": config}


JOB_UPDATE_FIELDS = ("start_command", "schedule", "timezone", "concurrency_policy", "timeout_seconds", "retries")


def job_update_from(application, data) -> dict:
    """Column changes a PATCH makes to a worker or cron app. A web app's job fields are not editable.
    They apply at the next deploy, like every other setting."""
    if application.kind == WEB or not any(k in data for k in JOB_UPDATE_FIELDS):
        return {}
    changes = {}
    if "start_command" in data:
        command = str(data["start_command"] or "").strip()
        if len(command) > MAX_COMMAND_LENGTH:
            raise JobConfigError(f"start_command must be at most {MAX_COMMAND_LENGTH} characters")
        changes["start_command"] = command or None
    if application.kind == CRON:
        merged = {**application.job_config, **{k: data[k] for k in JOB_UPDATE_FIELDS if k in data}}
        changes["job_config"] = cron_config(merged)
    return changes
