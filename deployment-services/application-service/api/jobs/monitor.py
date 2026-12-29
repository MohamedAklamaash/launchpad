"""Alerts for worker and cron apps, run in the health monitor's cycle (docs/APP_HEALTH_AND_ALERTS.md).

A failed cron run raises `cron_failed`; a worker with no live process raises `app_unhealthy` after the same
debounce a web app gets and `app_recovered` once it runs again. All of it goes through send_app_alert, so the
per-app cooldown and the per-user hourly cap apply unchanged."""
import logging
from datetime import datetime, timedelta

from api.jobs.config import jobs_enabled
from api.jobs.registry import resolve_runner
from api.jobs.types import FAILED
from api.models.application import Application
from api.services import app_alerts
from api.services.app_health import HEALTHY, UNHEALTHY
from shared.cloud_catalog import BACKGROUND_KINDS, CRON

logger = logging.getLogger(__name__)

RUNS_CHECKED = 5
WORKER_DOWN_DEBOUNCE = timedelta(minutes=10)
SEEN_KEY = "last_run_checked"
DOWN_SINCE_KEY = "worker_down_since"


def monitored_job_apps():
    return Application.objects.filter(
        status="ACTIVE", is_sleeping=False, kind__in=BACKGROUND_KINDS,
        infrastructure__exited_at__isnull=True, infrastructure__is_mock=False,
    ).select_related("infrastructure", "user")


def _finished_at(run):
    return run.finished_at or run.started_at


def check_cron(app, runner, now) -> None:
    seen = (app.job_state or {}).get(SEEN_KEY)
    seen_at = datetime.fromisoformat(seen) if seen else None
    runs = [r for r in runner.runs(app, RUNS_CHECKED) if _finished_at(r) is not None and r.status != "running"]
    if seen_at is not None:
        fresh_failures = [r for r in runs if r.status == FAILED and _finished_at(r) > seen_at]
        if fresh_failures:
            app_alerts.send_app_alert(app, app_alerts.CRON_FAILURE, _failure_reason(fresh_failures[0]))
    newest = max((_finished_at(r) for r in runs), default=None) or seen_at or now
    app.job_state = {**(app.job_state or {}), SEEN_KEY: max(newest, seen_at or newest).isoformat()}
    app.save(update_fields=["job_state"])


def _failure_reason(run) -> str:
    code = f"exit code {run.exit_code}" if run.exit_code is not None else "no exit code reported"
    when = run.started_at.strftime("%Y-%m-%d %H:%M UTC") if run.started_at else "recently"
    return f"The run that started {when} failed ({code})."


def check_worker(app, runner, now) -> None:
    state = dict(app.job_state or {})
    running = runner.worker_running(app)
    if running is None:
        return
    probe = HEALTHY if running else UNHEALTHY
    if probe != app.health_state:
        app.health_state, app.health_changed_at = probe, now
        app.save(update_fields=["health_state", "health_changed_at"])
    if running:
        state.pop(DOWN_SINCE_KEY, None)
        if app.health_alert_open:
            app_alerts.send_app_alert(app, app_alerts.APP_RECOVERED)
            app.health_alert_open = False
            app.save(update_fields=["health_alert_open"])
    else:
        since = datetime.fromisoformat(state.setdefault(DOWN_SINCE_KEY, now.isoformat()))
        debounced = now - since >= WORKER_DOWN_DEBOUNCE
        if not app.health_alert_open and debounced and app_alerts.send_app_alert(
            app, app_alerts.APP_UNHEALTHY, "The worker has no running process.",
        ):
            app.health_alert_open = True
            app.save(update_fields=["health_alert_open"])
    app.job_state = state
    app.save(update_fields=["job_state"])


def check_background_jobs(now) -> int:
    if not jobs_enabled():
        return 0
    checked = 0
    for app in monitored_job_apps():
        try:
            runner = resolve_runner(app)
            if runner is None:
                continue
            (check_cron if app.kind == CRON else check_worker)(app, runner, now)
            checked += 1
        except Exception as e:
            logger.warning("Background job check failed for application %s: %s", app.id, type(e).__name__)
    return checked
