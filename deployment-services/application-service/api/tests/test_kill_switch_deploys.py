"""Kill switch on the deploy path: every entry point goes through charge_deploy_quota, which refuses
with 503 `platform_paused`; the worker parks queued deploys without spending a retry."""
import json

import pytest
from shared import kill_switch


@pytest.fixture
def paused(monkeypatch):
    monkeypatch.setenv("LAUNCHPAD_KILL_SWITCH", "1")
    monkeypatch.setenv("LAUNCHPAD_KILL_SWITCH_REASON", "spend cap")


def test_deploy_quota_refuses_while_paused(paused):
    from api.services.deploy_quota import charge_deploy_quota, quota_exceeded_response

    with pytest.raises(kill_switch.PlatformPaused) as raised:
        charge_deploy_quota(user_id="u", organization_id="o", builds=True)
    resp = quota_exceeded_response(raised.value)
    assert resp.status_code == 503
    assert resp.data["code"] == "platform_paused" and resp.data["reason"] == "spend cap"


class FakeRedis:
    def __init__(self):
        self.zset, self.removed = {}, []

    def zadd(self, key, mapping):
        self.zset.update(mapping)

    def lrem(self, key, count, raw):
        self.removed.append(raw)


def test_park_job_requeues_without_spending_a_retry(monkeypatch):
    from api.services.deployment_queue import DeploymentQueue

    fake = FakeRedis()
    monkeypatch.setattr(DeploymentQueue, "get_redis", staticmethod(lambda: fake))
    job = {"app_id": "a", "action": "deploy", "retry_count": 1, "_raw": "RAW"}
    DeploymentQueue.park_job(job, 60)
    parked = json.loads(next(iter(fake.zset)))
    assert parked["retry_count"] == 1 and "_raw" not in parked
    assert fake.removed == ["RAW"]
