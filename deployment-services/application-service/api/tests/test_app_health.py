"""Application health state and the alerts built on it: the derivation table, the probe
classification, the monitor's state machine, and per-app and per-user alert dedupe. Redis and the
notification queue are faked; recipients come from real Membership and User rows."""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.services import app_alerts, app_health, app_health_monitor
from api.services.app_health import derive_health, probe_from_series

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("status,sleeping,probe,expected", [
    ("ACTIVE", False, "", "healthy"),
    ("ACTIVE", False, "healthy", "healthy"),
    ("ACTIVE", False, "degraded", "degraded"),
    ("ACTIVE", False, "unhealthy", "unhealthy"),
    ("ACTIVE", False, "garbage", "healthy"),
    ("ACTIVE", True, "unhealthy", "sleeping"),
    ("SLEEPING", False, "", "sleeping"),
    ("BUILDING", False, "unhealthy", "deploying"),
    ("PUSHING_IMAGE", False, "", "deploying"),
    ("DEPLOYING", False, "healthy", "deploying"),
    ("FAILED", False, "healthy", "unhealthy"),
    ("CREATED", False, "", "not_deployed"),
])
def test_derive_health_table(status, sleeping, probe, expected):
    assert derive_health(status=status, is_sleeping=sleeping, probe_state=probe).state == expected


def test_an_unprobed_running_app_does_not_claim_a_clean_check():
    health = derive_health(status="ACTIVE", is_sleeping=False)
    assert health.state == "healthy"
    assert health.reason == app_health.UNPROBED_REASON
    assert derive_health(status="ACTIVE", is_sleeping=False, probe_state="healthy").reason == app_health.REASONS["healthy"]


def test_account_ids_match_the_auth_service_derivation():
    assert str(app_alerts.account_id_for_email("  Foo@Example.com ")) == "b14dee24-392c-5967-a9ac-681229c9ca5f"


def test_failed_deploy_reason_says_so():
    assert derive_health(status="FAILED", is_sleeping=False).reason == "The last deploy failed"


@pytest.mark.parametrize("targets,desired,requests,errors,expected", [
    (None, 1, None, None, None),
    (0, 1, None, None, "unhealthy"),
    (1, 2, None, None, "degraded"),
    (2, 2, 100, 10, "healthy"),
    (2, 2, 100, 60, "degraded"),
    (2, 2, 10, 10, "healthy"),
    (1, 0, None, None, "healthy"),
])
def test_classify_probe(targets, desired, requests, errors, expected):
    assert app_health.classify_probe(
        healthy_targets=targets, desired_count=desired, requests=requests, errors_5xx=errors,
    ) == expected


def _points(values, end=NOW):
    return [{"t": (end - timedelta(minutes=len(values) - 1 - i)).isoformat(), "v": v} for i, v in enumerate(values)]


def test_probe_from_series_uses_only_recent_points():
    stale = {"healthy_targets": _points([0, 0], end=NOW - timedelta(hours=1))}
    assert probe_from_series(stale, 1, NOW) is None
    assert probe_from_series({}, 1, NOW) is None
    assert probe_from_series({"healthy_targets": _points([1, 1, 1])}, 1, NOW) == "healthy"


def test_one_zero_in_the_last_three_points_is_unhealthy():
    assert probe_from_series({"healthy_targets": _points([1, 1, 0])}, 1, NOW) == "unhealthy"
    assert probe_from_series({"healthy_targets": _points([0, 1, 1, 1])}, 1, NOW) == "healthy"


class FakeRedis:
    def __init__(self):
        self.store, self.expiry = {}, {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.store:
            return None
        self.store[key] = value
        self.expiry[key] = ex
        return True

    def incr(self, key):
        self.store[key] = int(self.store.get(key, 0)) + 1
        return self.store[key]

    def expire(self, key, seconds):
        self.expiry[key] = seconds

    def forget(self, prefix):
        for key in [k for k in self.store if k.startswith(prefix)]:
            del self.store[key]


@pytest.fixture
def alerts(monkeypatch):
    fake = FakeRedis()
    queued = []
    monkeypatch.setattr(app_alerts, "_dedupe_redis", lambda: fake)
    monkeypatch.setattr(app_alerts, "_queue", lambda: object())
    monkeypatch.setattr(app_alerts, "enqueue_infra_notification", lambda _client, payload: queued.append(payload))
    return SimpleNamespace(redis=fake, queued=queued)


@pytest.fixture
def make_app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(**overrides):
        user = User.objects.create(id=uuid.uuid4(), email=f"owner-{uuid.uuid4()}@example.com", user_name="Owner")
        infra = Infrastructure.objects.create(
            user=user, name="prod-infra", cloud_provider="aws", code="123456789012", is_cloud_authenticated=True,
            organization_id=uuid.uuid4(),
        )
        fields = {
            "user": user, "infrastructure": infra, "name": "web-api", "project_remote_url": "https://github.com/o/r",
            "project_branch": "main", "project_commit_hash": "a" * 40, "status": "ACTIVE",
            "organization_id": infra.organization_id,
        }
        return Application.objects.create(**{**fields, **overrides})

    return _make


def _org_member(app, role, email=None):
    from api.models.membership import Membership
    from api.models.organization import Organization
    from api.models.user import User

    org, _ = Organization.objects.get_or_create(id=app.organization_id, defaults={"owner_account_id": uuid.uuid4()})
    user = User.objects.create(id=uuid.uuid4(), email=email or f"{role}-{uuid.uuid4()}@example.com", user_name=role)
    Membership.objects.create(organization=org, account_id=app_alerts.account_id_for_email(user.email), role=role)
    return user


@pytest.mark.django_db
def test_with_orgs_off_only_the_app_owner_is_alerted(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    app = make_app()
    assert app_alerts.send_app_alert(app, app_alerts.DEPLOY_FAILURE, "boom") is True
    assert [p["email"] for p in alerts.queued] == [app.user.email]
    payload = alerts.queued[0]
    assert payload["event"] == "deploy_failure" and payload["app_name"] == "web-api"
    assert payload["infra_name"] == "prod-infra" and payload["error"] == "boom"


@pytest.mark.django_db
def test_with_orgs_on_only_owners_and_admins_are_alerted(make_app, alerts, settings):
    settings.ORGS_ENABLED = True
    app = make_app()
    owner = _org_member(app, "owner")
    admin = _org_member(app, "admin")
    _org_member(app, "developer")
    _org_member(app, "viewer")
    app_alerts.send_app_alert(app, app_alerts.APP_UNHEALTHY, "x")
    assert sorted(p["email"] for p in alerts.queued) == sorted([owner.email, admin.email])


@pytest.mark.django_db
def test_a_member_of_another_org_is_not_alerted(make_app, alerts, settings):
    settings.ORGS_ENABLED = True
    app = make_app()
    other = make_app()
    _org_member(other, "owner")
    app_alerts.send_app_alert(app, app_alerts.APP_UNHEALTHY, "x")
    assert alerts.queued == []


@pytest.mark.django_db
def test_alerts_off_sends_nothing(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    app = make_app(alerts_enabled=False)
    assert app_alerts.send_app_alert(app, app_alerts.DEPLOY_FAILURE, "boom") is False
    assert alerts.queued == []


@pytest.mark.django_db
def test_the_same_event_for_the_same_app_is_sent_once_per_cooldown(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    app = make_app()
    assert app_alerts.send_app_alert(app, app_alerts.DEPLOY_FAILURE, "boom") is True
    assert app_alerts.send_app_alert(app, app_alerts.DEPLOY_FAILURE, "boom again") is False
    assert len(alerts.queued) == 1
    assert alerts.redis.expiry[f"app_alert:{app.id}:deploy_failure"] == 15 * 60
    assert app_alerts.send_app_alert(app, app_alerts.APP_UNHEALTHY, "x") is True


@pytest.mark.django_db
def test_a_user_is_capped_across_apps(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    owner_app = make_app()
    sent = []
    for i in range(app_alerts.USER_MAX_PER_WINDOW + 3):
        sibling = make_app(name=f"app-{i}", user=owner_app.user, infrastructure=owner_app.infrastructure)
        sent.append(app_alerts.send_app_alert(sibling, app_alerts.DEPLOY_FAILURE, "boom"))
    assert sent.count(True) == app_alerts.USER_MAX_PER_WINDOW
    assert len(alerts.queued) == app_alerts.USER_MAX_PER_WINDOW


@pytest.mark.django_db
def test_a_queue_failure_never_raises(make_app, alerts, monkeypatch, settings):
    settings.ORGS_ENABLED = False
    app = make_app()

    def broken(_client, _payload):
        raise ConnectionError("redis down")

    monkeypatch.setattr(app_alerts, "enqueue_infra_notification", broken)
    assert app_alerts.send_app_alert(app, app_alerts.DEPLOY_FAILURE, "boom") is False


@pytest.mark.django_db
def test_failed_deploy_marks_the_app_and_alerts_with_the_sanitized_error(make_app, alerts, settings):
    from api.services.application_deployment_service import mark_deploy_failed

    settings.ORGS_ENABLED = False
    app = make_app(status="DEPLOYING")
    mark_deploy_failed(app, RuntimeError("ECS deployment circuit breaker triggered"))
    app.refresh_from_db()
    assert app.status == "FAILED"
    assert [p["event"] for p in alerts.queued] == ["deploy_failure"]
    assert alerts.queued[0]["error"] == app.error_message


def _probe(app, state, at):
    app_health_monitor.apply_probe(app, state, at)
    app.refresh_from_db()


@pytest.mark.django_db
def test_unhealthy_alerts_only_after_the_debounce_and_only_once(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    app = make_app()
    _probe(app, "unhealthy", NOW)
    _probe(app, "unhealthy", NOW + timedelta(minutes=5))
    assert alerts.queued == []
    _probe(app, "unhealthy", NOW + timedelta(minutes=10))
    _probe(app, "unhealthy", NOW + timedelta(minutes=15))
    assert [p["event"] for p in alerts.queued] == ["app_unhealthy"]
    assert app.health_alert_open is True


@pytest.mark.django_db
def test_recovery_alerts_only_when_an_unhealthy_alert_went_out(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    quiet = make_app()
    _probe(quiet, "unhealthy", NOW)
    _probe(quiet, "healthy", NOW + timedelta(minutes=5))
    assert alerts.queued == []

    loud = make_app(name="loud")
    _probe(loud, "unhealthy", NOW)
    _probe(loud, "unhealthy", NOW + timedelta(minutes=10))
    _probe(loud, "healthy", NOW + timedelta(minutes=15))
    assert [p["event"] for p in alerts.queued] == ["app_unhealthy", "app_recovered"]
    assert loud.health_alert_open is False


@pytest.mark.django_db
def test_a_flapping_app_cannot_spam(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    app = make_app()
    at = NOW
    for _ in range(6):
        _probe(app, "unhealthy", at)
        _probe(app, "unhealthy", at + timedelta(minutes=10))
        _probe(app, "healthy", at + timedelta(minutes=15))
        at += timedelta(minutes=20)
    events = [p["event"] for p in alerts.queued]
    assert events.count("app_unhealthy") == 1 and events.count("app_recovered") == 1


@pytest.mark.django_db
def test_no_signal_leaves_state_and_alert_untouched(make_app, alerts, settings):
    settings.ORGS_ENABLED = False
    app = make_app()
    _probe(app, "unhealthy", NOW)
    _probe(app, None, NOW + timedelta(minutes=30))
    assert app.health_state == "unhealthy" and alerts.queued == []


@pytest.mark.django_db
def test_monitor_skips_sleeping_failed_mock_and_exited_apps_but_keeps_probing_muted_ones(make_app, schema_db):
    from api.models.infrastructure import Infrastructure

    watched = make_app(name="watched")
    make_app(name="asleep", is_sleeping=True)
    make_app(name="failed", status="FAILED")
    muted = make_app(name="muted", alerts_enabled=False)
    mock_app = make_app(name="mock")
    Infrastructure.objects.filter(id=mock_app.infrastructure_id).update(is_mock=True)
    gone = make_app(name="gone")
    Infrastructure.objects.filter(id=gone.infrastructure_id).update(exited_at=NOW)
    assert {a.id for a in app_health_monitor.monitored_apps()} == {watched.id, muted.id}


@pytest.mark.django_db
def test_probe_cycle_survives_one_app_failing(make_app, monkeypatch, alerts, settings):
    settings.ORGS_ENABLED = False
    broken = make_app(name="broken")
    fine = make_app(name="fine")
    calls = []

    def fake_probe(app, now):
        if app.id == broken.id:
            raise RuntimeError("cloudwatch down")
        calls.append(app.id)
        return "unhealthy"

    monkeypatch.setattr(app_health_monitor, "probe_app", fake_probe)
    assert app_health_monitor.run_probe_cycle(NOW) == 1
    fine.refresh_from_db()
    assert calls == [fine.id] and fine.health_state == "unhealthy"
