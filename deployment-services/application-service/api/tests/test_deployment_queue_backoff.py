"""#239: a failed job is retried after a backoff (5s / 20s / 60s), not immediately, so a
deploy queued right after provisioning survives the environment-mirror propagation window.
Promotion is generic: every job kind and every provider goes through the same queue."""
import json

import pytest

from api.services.deployment_queue import DeploymentQueue as Q


class FakeRedis:
    def __init__(self):
        self.lists, self.zsets = {}, {}

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)

    def lrem(self, key, count, value):
        items = self.lists.get(key, [])
        if value in items:
            items.reverse() if count < 0 else None
            items.remove(value)
            items.reverse() if count < 0 else None
            return 1
        return 0

    def zadd(self, key, mapping):
        self.zsets.setdefault(key, {}).update(mapping)

    def zrangebyscore(self, key, low, high, start=0, num=None):
        due = sorted((s, m) for m, s in self.zsets.get(key, {}).items() if s <= high)
        members = [m for _, m in due][start:]
        return members[:num] if num is not None else members

    def zrem(self, key, member):
        return 1 if self.zsets.get(key, {}).pop(member, None) is not None else 0


@pytest.fixture
def r(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(Q, "get_redis", staticmethod(lambda: fake))
    return fake


def _in_flight(r, job):
    raw = json.dumps(job)
    r.rpush(Q.PROCESSING_QUEUE, raw)
    return {**job, "_raw": raw}


def test_nack_schedules_the_retry_with_backoff_instead_of_requeueing_now(r, monkeypatch):
    monkeypatch.setattr("api.services.deployment_queue.time.time", lambda: 1000.0)
    Q.nack_job(_in_flight(r, {"app_id": "a", "action": "deploy", "retry_count": 0}))
    assert r.lists.get(Q.QUEUE_NAME, []) == []
    assert r.lists[Q.PROCESSING_QUEUE] == []
    [(member, score)] = r.zsets[Q.DELAYED_QUEUE].items()
    assert json.loads(member)["retry_count"] == 1
    assert score == 1005.0


@pytest.mark.parametrize("retry_count,delay", [(1, 5), (2, 20), (3, 60), (9, 60)])
def test_backoff_grows(retry_count, delay):
    assert Q.retry_delay(retry_count) == delay


def test_promotion_respects_the_score(r):
    r.zadd(Q.DELAYED_QUEUE, {"due": 100.0, "later": 200.0})
    assert Q.promote_due_jobs(now=150.0) == 1
    assert r.lists[Q.QUEUE_NAME] == ["due"]
    assert r.zsets[Q.DELAYED_QUEUE] == {"later": 200.0}
    assert Q.promote_due_jobs(now=150.0) == 0


def test_a_job_another_worker_already_promoted_is_not_duplicated(r, monkeypatch):
    r.zadd(Q.DELAYED_QUEUE, {"job": 1.0})
    original = r.zrem

    def raced(key, member):
        original(key, member)
        return 0

    monkeypatch.setattr(r, "zrem", raced)
    assert Q.promote_due_jobs(now=10.0) == 0
    assert r.lists[Q.QUEUE_NAME] == []


def test_dlq_after_the_last_retry_is_unchanged(r):
    Q.nack_job(_in_flight(r, {"app_id": "a", "action": "deploy", "retry_count": Q.MAX_RETRIES}))
    assert [json.loads(j)["retry_count"] for j in r.lists[Q.DLQ_NAME]] == [Q.MAX_RETRIES + 1]
    assert r.zsets.get(Q.DELAYED_QUEUE, {}) == {}


def test_three_failures_span_the_backoff_not_milliseconds(r, monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr("api.services.deployment_queue.time.time", lambda: clock["now"])
    job = {"app_id": "a", "action": "deploy", "retry_count": 0}
    attempts = []
    for _ in range(Q.MAX_RETRIES):
        Q.nack_job(_in_flight(r, job))
        assert Q.promote_due_jobs() == 0
        clock["now"] += Q.retry_delay(job["retry_count"] + 1)
        assert Q.promote_due_jobs() == 1
        raw = r.lists[Q.QUEUE_NAME].pop(0)
        job = json.loads(raw)
        attempts.append(clock["now"])
    assert attempts == [5.0, 25.0, 85.0]
