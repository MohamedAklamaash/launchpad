import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from django.db import close_old_connections

from api.jobs.monitor import check_background_jobs
from api.models.application import Application
from api.services import app_alerts
from api.services.app_health import UNHEALTHY, derive_health, probe_from_series
from api.services.app_metrics_service import AppMetricsService

logger = logging.getLogger(__name__)

POLL_SECONDS = int(os.environ.get("APP_HEALTH_POLL_SECONDS", "300"))
UNHEALTHY_DEBOUNCE = timedelta(minutes=10)
LOCK_KEY = "app_health_monitor:lock"


def probe_app(app: Application, now: datetime) -> str | None:
    result = AppMetricsService().fetch_metrics(app, "1h")
    return probe_from_series(result.series, app.desired_count, now)


def apply_probe(app: Application, probe: str | None, now: datetime) -> None:
    if probe is None:
        return
    if probe != app.health_state:
        app.health_state = probe
        app.health_changed_at = now
        app.save(update_fields=["health_state", "health_changed_at"])
    if probe == UNHEALTHY:
        if not app.health_alert_open and now - app.health_changed_at >= UNHEALTHY_DEBOUNCE:
            reason = derive_health(status=app.status, is_sleeping=app.is_sleeping, probe_state=probe).reason
            if app_alerts.send_app_alert(app, app_alerts.APP_UNHEALTHY, reason):
                app.health_alert_open = True
                app.save(update_fields=["health_alert_open"])
    elif app.health_alert_open:
        app_alerts.send_app_alert(app, app_alerts.APP_RECOVERED)
        app.health_alert_open = False
        app.save(update_fields=["health_alert_open"])


def monitored_apps():
    return Application.objects.filter(
        status="ACTIVE", is_sleeping=False, kind="web",
        infrastructure__exited_at__isnull=True, infrastructure__is_mock=False,
    ).select_related("infrastructure", "user")


def run_probe_cycle(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    check_background_jobs(now)
    probed = 0
    for app in monitored_apps():
        try:
            apply_probe(app, probe_app(app, now), now)
            probed += 1
        except Exception as e:
            logger.warning("Health probe failed for application %s: %s", app.id, type(e).__name__)
    return probed


def _acquire_cycle_lock() -> bool:
    return bool(app_alerts._dedupe_redis().set(LOCK_KEY, "1", nx=True, ex=max(POLL_SECONDS - 10, 30)))


def _monitor_loop():
    while True:
        time.sleep(POLL_SECONDS)
        try:
            close_old_connections()
            if _acquire_cycle_lock():
                run_probe_cycle()
        except Exception:
            logger.exception("Health monitor cycle failed")


def start_health_monitor() -> bool:
    if POLL_SECONDS <= 0:
        return False
    threading.Thread(target=_monitor_loop, daemon=True, name="app-health-monitor").start()
    return True
