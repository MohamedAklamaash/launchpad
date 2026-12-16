"""Platform kill switch (shared/kill_switch.py): env or admin API pauses new provisioning and
databases with a 503 `platform_paused`; teardown stays allowed; the admin API is off without
PLATFORM_ADMIN_TOKEN and bearer-authenticated; a Redis outage reads as off."""
import json
import uuid

import pytest
from django.test import RequestFactory
from rest_framework.test import APIRequestFactory, force_authenticate
from shared import kill_switch


class FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(kill_switch, "_redis", lambda: fake)
    monkeypatch.delenv("LAUNCHPAD_KILL_SWITCH", raising=False)
    return fake


@pytest.fixture
def owner(db):
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t", role="super_admin")


def _admin(method, token=None, body=None):
    from api.views.kill_switch import kill_switch_view

    factory = RequestFactory()
    headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
    if method == "get":
        request = factory.get("/api/v1/admin/kill-switch/", **headers)
    else:
        request = factory.post("/api/v1/admin/kill-switch/", json.dumps(body or {}), content_type="application/json", **headers)
    return kill_switch_view(request)


def test_off_by_default_and_on_by_env(fake_redis, monkeypatch):
    assert not kill_switch.is_paused()
    monkeypatch.setenv("LAUNCHPAD_KILL_SWITCH", "1")
    monkeypatch.setenv("LAUNCHPAD_KILL_SWITCH_REASON", "billing spike")
    state = kill_switch.state()
    assert state["paused"] and state["source"] == "env" and state["reason"] == "billing spike"
    with pytest.raises(kill_switch.PlatformPaused) as raised:
        kill_switch.require_running()
    assert raised.value.status_code == 503
    assert raised.value.as_response_body()["code"] == "platform_paused"


def test_redis_outage_reads_as_off(monkeypatch):
    monkeypatch.delenv("LAUNCHPAD_KILL_SWITCH", raising=False)

    def broken():
        raise ConnectionError("down")

    monkeypatch.setattr(kill_switch, "_redis", broken)
    assert kill_switch.state()["source"] == "unavailable"
    assert not kill_switch.is_paused()


def test_admin_api_is_off_without_a_token(fake_redis, monkeypatch):
    monkeypatch.delenv("PLATFORM_ADMIN_TOKEN", raising=False)
    assert _admin("get", "anything").status_code == 404


def test_admin_api_rejects_a_wrong_bearer(fake_redis, monkeypatch):
    monkeypatch.setenv("PLATFORM_ADMIN_TOKEN", "s3cret")
    assert _admin("get", "nope").status_code == 401
    assert _admin("get").status_code == 401


def test_admin_api_pauses_and_resumes(fake_redis, monkeypatch):
    monkeypatch.setenv("PLATFORM_ADMIN_TOKEN", "s3cret")
    assert _admin("post", "s3cret", {"paused": True}).status_code == 400
    resp = _admin("post", "s3cret", {"paused": True, "reason": "runaway spend", "by": "ops"})
    assert resp.status_code == 200
    assert json.loads(resp.content)["paused"] is True
    assert json.loads(_admin("get", "s3cret").content)["reason"] == "runaway spend"
    assert kill_switch.is_paused()
    assert json.loads(_admin("post", "s3cret", {"paused": False}).content)["paused"] is False
    assert not kill_switch.is_paused()


def test_paused_platform_refuses_new_infrastructure(fake_redis, owner):
    from api.views.infrastructure import infrastructure_list_create

    kill_switch.pause("maintenance", "ops")
    request = APIRequestFactory().post(
        "/api/v1/infrastructures/", {"name": "x", "cloud_provider": "aws", "code": "123456789012"}, format="json",
    )
    force_authenticate(request, user=owner)
    resp = infrastructure_list_create(request)
    assert resp.status_code == 503
    assert resp.data["code"] == "platform_paused"


def test_paused_platform_refuses_new_databases(fake_redis, owner):
    from api.services.database_service import DatabaseService

    kill_switch.pause("maintenance", "ops")
    with pytest.raises(kill_switch.PlatformPaused):
        DatabaseService().create_database(owner.id, uuid.uuid4(), {"engine": "postgres"})


def test_teardown_is_never_paused(fake_redis, owner, monkeypatch):
    from unittest.mock import MagicMock

    from api.models.infrastructure import Infrastructure
    from api.views.nuke import infrastructure_nuke

    monkeypatch.setattr("api.services.nuke_service.InfraQueue", MagicMock())
    infra = Infrastructure.objects.create(
        user=owner, name="demo", cloud_provider="gcp", max_cpu=1, max_memory=1, code="p", is_mock=True,
    )
    kill_switch.pause("maintenance", "ops")
    request = APIRequestFactory().post(f"/api/v1/infrastructures/{infra.id}/nuke/", {"confirm_name": "demo"}, format="json")
    force_authenticate(request, user=owner)
    assert infrastructure_nuke(request, infra_id=str(infra.id)).status_code == 202
