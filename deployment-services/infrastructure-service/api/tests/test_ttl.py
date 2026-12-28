"""Trial mode: an infrastructure deletes itself (through the normal deletion run) at expires_at
unless extended; warning emails before; per-infrastructure or organization default; off by default."""
import uuid
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from django.utils import timezone


@pytest.fixture
def infra(db, monkeypatch):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    monkeypatch.setattr("api.services.nuke_service.InfraQueue", MagicMock())
    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t", role="super_admin")
    infra = Infrastructure.objects.create(
        user=owner, name="trial", cloud_provider="gcp", max_cpu=1, max_memory=1, code="p", is_mock=True,
        is_cloud_authenticated=True,
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    return infra


@pytest.fixture
def emails(monkeypatch):
    sent = MagicMock()
    monkeypatch.setattr("api.services.ttl.NotificationService.send_ttl_warning", sent)
    return sent


def test_hours_are_validated():
    from api.services.ttl import MAX_TTL_HOURS, parse_hours

    assert parse_hours(None) is None and parse_hours("") is None
    assert parse_hours("48") == 48
    for bad in (0, MAX_TTL_HOURS + 1, "soon", 1.5j):
        with pytest.raises(ValueError):
            parse_hours(bad)


def test_off_by_default_and_org_default_applies_on_create(infra):
    from api.services import ttl

    ttl.apply_on_create(infra, None)
    assert infra.expires_at is None
    org_id = uuid.uuid4()
    infra.organization_id = org_id
    ttl.set_org_default(org_id, 72, by=infra.user_id)
    ttl.apply_on_create(infra, None)
    assert timedelta(hours=71) < infra.expires_at - timezone.now() <= timedelta(hours=72)
    ttl.apply_on_create(infra, 2)
    assert infra.expires_at - timezone.now() <= timedelta(hours=2)


def test_warnings_go_out_once_each_then_the_run_starts(infra, emails, settings):
    from api.models.nuke_run import NukeRun
    from api.services import ttl

    settings.TTL_WARNING_HOURS = (24, 1)
    ttl.set_ttl(infra, 30)
    now = timezone.now()
    assert ttl.sweep(now)["warned"] == []

    ttl.sweep(now + timedelta(hours=7))
    ttl.sweep(now + timedelta(hours=8))
    assert emails.call_count == 1

    ttl.sweep(now + timedelta(hours=29, minutes=30))
    assert emails.call_count == 2

    result = ttl.sweep(now + timedelta(hours=31))
    assert result["started"] == [str(infra.id)]
    run = NukeRun.objects.get(infrastructure_id=infra.id)
    assert run.status == "PENDING" and run.confirm_name == "trial"


def test_extending_restarts_the_clock_and_the_warnings(infra, emails, settings):
    from api.services import ttl

    settings.TTL_WARNING_HOURS = (24,)
    ttl.set_ttl(infra, 2)
    ttl.sweep()
    assert emails.call_count == 1
    state = ttl.set_ttl(infra, 48)
    assert state["warnings_sent"] == []
    assert ttl.sweep()["warned"] == []


def test_an_expired_infrastructure_mid_operation_is_retried_next_tick(infra, emails):
    from api.models.environment import Environment
    from api.services import ttl

    ttl.set_ttl(infra, 1)
    Environment.objects.filter(infrastructure=infra).update(status="PROVISIONING")
    assert ttl.sweep(timezone.now() + timedelta(hours=2))["started"] == []
    Environment.objects.filter(infrastructure=infra).update(status="ACTIVE")
    assert ttl.sweep(timezone.now() + timedelta(hours=2))["started"] == [str(infra.id)]


def test_ttl_endpoint_sets_and_clears(infra):
    from api.views.ttl import infrastructure_ttl
    from rest_framework.test import APIRequestFactory, force_authenticate

    def post(body):
        request = APIRequestFactory().post(f"/api/v1/infrastructures/{infra.id}/ttl/", body, format="json")
        force_authenticate(request, user=infra.user)
        return infrastructure_ttl(request, infra_id=str(infra.id))

    assert post({"hours": 0}).status_code == 400
    resp = post({"hours": 12})
    assert resp.status_code == 200 and resp.data["expires_at"]
    assert post({"hours": None}).data["expires_at"] is None


def test_zero_on_create_overrides_the_org_default(infra):
    from api.services import ttl

    org_id = uuid.uuid4()
    infra.organization_id = org_id
    ttl.set_org_default(org_id, 72, by=infra.user_id)
    ttl.apply_on_create(infra, ttl.parse_create_hours(0))
    assert infra.expires_at is None
    assert ttl.parse_create_hours(None) is None


def test_extend_adds_to_the_time_left_and_caps(infra):
    from api.services import ttl

    ttl.set_ttl(infra, 10)
    before = infra.expires_at
    ttl.extend_ttl(infra, 24)
    assert infra.expires_at - before == timedelta(hours=24)
    ttl.extend_ttl(infra, ttl.MAX_TTL_HOURS)
    assert infra.expires_at - timezone.now() <= timedelta(hours=ttl.MAX_TTL_HOURS)


def test_extend_needs_a_running_timer(infra):
    from api.views.ttl import infrastructure_ttl
    from rest_framework.test import APIRequestFactory, force_authenticate

    request = APIRequestFactory().post(f"/api/v1/infrastructures/{infra.id}/ttl/", {"extend_hours": 24}, format="json")
    force_authenticate(request, user=infra.user)
    assert infrastructure_ttl(request, infra_id=str(infra.id)).status_code == 400


def _fail_latest_run(infra, step_status="failed", hours_ago=0):
    from api.models.nuke_run import NukeRun

    run = NukeRun.objects.filter(infrastructure_id=infra.id).latest("created_at")
    run.status = "FAILED"
    run.finished_at = timezone.now() - timedelta(hours=hours_ago)
    run.steps = [{"key": "destroy", "label": "x", "status": step_status, "detail": None}]
    run.save()
    from api.models.environment import Environment
    Environment.objects.filter(infrastructure=infra).update(status="ERROR")


def test_a_failed_ttl_run_is_not_restarted_every_tick(infra, emails, settings):
    from api.services import ttl

    settings.TTL_RETRY_AFTER_HOURS = 6
    ttl.set_ttl(infra, 1)
    later = timezone.now() + timedelta(hours=2)
    assert ttl.sweep(later)["started"] == [str(infra.id)]
    _fail_latest_run(infra)
    assert ttl.sweep(later)["started"] == []
    _fail_latest_run(infra, hours_ago=7)
    assert ttl.sweep(later)["started"] == [str(infra.id)]


@pytest.mark.parametrize("status", ["policy_refresh_required", "customer_action_required"])
def test_a_ttl_run_waiting_on_a_person_is_never_restarted(infra, emails, status):
    from api.services import ttl

    ttl.set_ttl(infra, 1)
    later = timezone.now() + timedelta(hours=2)
    ttl.sweep(later)
    _fail_latest_run(infra, step_status=status, hours_ago=100)
    assert ttl.sweep(later)["started"] == []


def test_a_never_onboarded_infrastructure_is_just_removed(infra, emails, monkeypatch):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.nuke_run import NukeRun
    from api.services import ttl

    monkeypatch.setattr("api.services.platform_dns.teardown.has_live_dns_state", lambda infra_id: False)
    Infrastructure.objects.filter(id=infra.id).update(is_cloud_authenticated=False)
    Environment.objects.filter(infrastructure=infra).update(status="PENDING")
    infra.refresh_from_db()
    ttl.set_ttl(infra, 1)
    assert ttl.sweep(timezone.now() + timedelta(hours=2))["started"] == [str(infra.id)]
    assert not Infrastructure.objects.filter(id=infra.id).exists()
    assert not NukeRun.objects.filter(infrastructure_id=infra.id).exists()


@pytest.fixture
def owner(db):
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"o-{uuid.uuid4()}@x.com", user_name="o", role="super_admin")


def _create(owner, **extra):
    from api.services.infrastructure import InfrastructureService

    data = {"name": f"n-{uuid.uuid4()}", "cloud_provider": "AWS", "max_cpu": 1, "max_memory": 1, "code": "123456789012"}
    return InfrastructureService().create_infrastructure(user_id=owner.id, infra_data={**data, **extra})


def _expires_at(created):
    from api.models.infrastructure import Infrastructure

    return Infrastructure.objects.get(id=created["id"]).expires_at


def test_ttl_hours_on_create_sets_expires_at(owner):
    """The wizard's ttl_hours reaches the row: it is read before the create fields are filtered."""
    expires_at = _expires_at(_create(owner, ttl_hours=2))
    assert expires_at is not None
    assert timedelta(hours=1, minutes=59) < expires_at - timezone.now() <= timedelta(hours=2)


def test_create_without_ttl_hours_stays_off(owner):
    assert _expires_at(_create(owner)) is None


def test_bad_ttl_hours_on_create_is_refused(owner):
    with pytest.raises(ValueError):
        _create(owner, ttl_hours="soon")
