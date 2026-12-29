from api.jobs import cron
from api.jobs.registry import resolve_runner
from shared.cloud_catalog import CRON

NEXT_RUNS = 3


def job_summary(application) -> dict | None:
    """The cron schedule as the API shows it: the stored configuration, a plain-language description, the
    next runs (none while the app sleeps) and what the target enforces. None for every other kind."""
    if application.kind != CRON or not application.job_config:
        return None
    config = application.job_config
    zone_name = config.get("timezone") or "UTC"
    runner = resolve_runner(application)
    upcoming = [] if application.is_sleeping else cron.next_runs(config["schedule"], zone_name, NEXT_RUNS)
    return {
        **config,
        "description": cron.describe(config["schedule"], zone_name),
        "next_runs": [t.isoformat() for t in upcoming],
        "enforces": dict(runner.enforces) if runner else {"timeout": False, "retries": False},
    }


def job_fields(application) -> dict:
    return {"kind": application.kind, "start_command": application.start_command or "", "job": job_summary(application)}


def cron_preview(schedule, timezone_name) -> dict:
    try:
        parsed = cron.parse(schedule)
        cron.zone(timezone_name)
    except cron.CronError as e:
        return {"valid": False, "error": str(e), "description": None, "next_runs": []}
    runs = cron.next_runs(parsed.expression, timezone_name, NEXT_RUNS)
    return {
        "valid": True, "error": None, "description": cron.describe(parsed.expression, timezone_name),
        "next_runs": [t.isoformat() for t in runs],
    }
