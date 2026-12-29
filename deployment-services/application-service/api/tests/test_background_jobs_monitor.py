"""Alerts for worker and cron apps: a failed cron run emails owners and admins once per cooldown through the
same path as every other app alert, and a worker with no process raises the unhealthy alert after the
usual debounce."""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.jobs import monitor
from api.jobs.types import FAILED, SUCCEEDED, JobRun
from api.services import app_alerts, app_health_monitor
from api.tests.test_app_health import FakeRedis

NOW = datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def jobs_on(settings):
    settings.BACKGROUND_JOBS_ENABLED = True
    settings.ORGS_ENABLED = False


@pytest.fixture
def alerts(monkeypatch):
    fake, queued = FakeRedis(), []
    monkeypatch.setattr(app_alerts, "_dedupe_redis", lambda: fake)
    monkeypatch.setattr(app_alerts, "_queue", lambda: object())
    monkeypatch.setattr(app_alerts, "enqueue_infra_notification", lambda _client, payload: queued.append(payload))
    return SimpleNamespace(redis=fake, queued=queued)


class FakeRunner:
    def __init__(self):
        self.history = []
        self.running = True

    def runs(self, application, limit):
        return self.history[:limit]

    def worker_running(self, application):
        return self.running


@pytest.fixture
def runner(monkeypatch):
    fake = FakeRunner()
    monkeypatch.setattr(monitor, "resolve_runner", lambda _app: fake)
    return fake


@pytest.fixture
def make_job(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(kind="cron", **overrides):
        user = User.objects.create(id=uuid.uuid4(), email=f"o-{uuid.uuid4()}@example.com", user_name="Owner")
        infra = Infrastructure.objects.create(
            user=user, name="prod", cloud_provider="aws", code="123456789012", is_cloud_authenticated=True,
            organization_id=uuid.uuid4(),
        )
        fields = {
            "user": user, "infrastructure": infra, "name": "nightly", "project_remote_url": "https://github.com/o/r",
            "project_branch": "main", "project_commit_hash": "a" * 40, "status": "ACTIVE", "kind": kind,
            "organization_id": infra.organization_id,
        }
        return Application.objects.create(**{**fields, **overrides})

    return _make


def _run(minutes_ago, status, code=None):
    start = NOW - timedelta(minutes=minutes_ago)
    return JobRun(start, start + timedelta(seconds=20), code, status)


@pytest.mark.django_db
def test_a_failed_run_after_the_first_check_alerts_once_and_not_again(make_job, runner, alerts):
    app = make_job()
    runner.history = [_run(600, FAILED, 1)]
    monitor.check_background_jobs(NOW)
    assert alerts.queued == []

    runner.history = [_run(5, FAILED, 2), _run(600, FAILED, 1)]
    monitor.check_background_jobs(NOW + timedelta(minutes=5))
    assert [p["event"] for p in alerts.queued] == ["cron_failed"]
    assert "exit code 2" in alerts.queued[0]["error"] and alerts.queued[0]["app_name"] == "nightly"

    monitor.check_background_jobs(NOW + timedelta(minutes=10))
    assert len(alerts.queued) == 1
    app.refresh_from_db()
    assert app.job_state["last_run_checked"]


@pytest.mark.django_db
def test_a_cron_failing_every_minute_still_sends_one_email_per_cooldown(make_job, runner, alerts):
    make_job()
    runner.history = []
    monitor.check_background_jobs(NOW)
    for minute in range(1, 6):
        runner.history = [_run(0, FAILED, 1)]
        runner.history[0] = JobRun(NOW + timedelta(minutes=minute), NOW + timedelta(minutes=minute, seconds=5), 1, FAILED)
        monitor.check_background_jobs(NOW + timedelta(minutes=minute))
    assert len(alerts.queued) == 1
    assert alerts.redis.expiry[next(k for k in alerts.redis.store if k.endswith(":cron_failed"))] == 15 * 60


@pytest.mark.django_db
def test_successful_runs_never_alert(make_job, runner, alerts):
    make_job()
    runner.history = [_run(900, SUCCEEDED, 0)]
    monitor.check_background_jobs(NOW)
    runner.history = [_run(5, SUCCEEDED, 0), _run(900, SUCCEEDED, 0)]
    monitor.check_background_jobs(NOW + timedelta(minutes=5))
    assert alerts.queued == []


@pytest.mark.django_db
def test_muted_sleeping_and_flag_off_apps_send_nothing(make_job, runner, alerts, settings):
    muted = make_job(name="muted", alerts_enabled=False)
    make_job(name="asleep", is_sleeping=True)
    runner.history = [_run(900, FAILED, 1)]
    monitor.check_background_jobs(NOW)
    runner.history = [_run(5, FAILED, 1), *runner.history]
    monitor.check_background_jobs(NOW + timedelta(minutes=5))
    assert alerts.queued == []
    assert {a.id for a in monitor.monitored_job_apps()} == {muted.id}

    settings.BACKGROUND_JOBS_ENABLED = False
    assert monitor.check_background_jobs(NOW) == 0


@pytest.mark.django_db
def test_a_worker_with_no_process_is_unhealthy_after_the_debounce_and_recovers(make_job, runner, alerts):
    app = make_job("worker")
    runner.running = False

    monitor.check_background_jobs(NOW)
    app.refresh_from_db()
    assert app.health_state == "unhealthy" and alerts.queued == []

    monitor.check_background_jobs(NOW + timedelta(minutes=11))
    assert [p["event"] for p in alerts.queued] == ["app_unhealthy"]

    runner.running = True
    monitor.check_background_jobs(NOW + timedelta(minutes=20))
    app.refresh_from_db()
    assert [p["event"] for p in alerts.queued] == ["app_unhealthy", "app_recovered"]
    assert app.health_state == "healthy" and not app.health_alert_open


@pytest.mark.django_db
def test_web_apps_are_not_probed_as_jobs_and_jobs_are_not_probed_as_web(make_job):
    web = make_job("web", name="site")
    cron = make_job("cron", name="batch")
    worker = make_job("worker", name="queue")

    assert {a.id for a in app_health_monitor.monitored_apps()} == {web.id}
    assert {a.id for a in monitor.monitored_job_apps()} == {cron.id, worker.id}


@pytest.mark.django_db
def test_one_broken_check_does_not_stop_the_cycle(make_job, monkeypatch, alerts):
    make_job("worker", name="a")
    make_job("worker", name="b")
    seen = []

    def resolve(app):
        if app.name == "a":
            raise RuntimeError("cloud down")
        seen.append(app.name)
        return SimpleNamespace(worker_running=lambda _app: True)

    monkeypatch.setattr(monitor, "resolve_runner", resolve)
    assert monitor.check_background_jobs(NOW) == 1 and seen == ["b"]
