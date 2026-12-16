"""Every AMQP consumer thread is supervised (restarted however it ends) and reports liveness
through Redis, where the gunicorn /api/v1/metrics/ endpoint reads it: consumers run in the
worker containers, which serve no HTTP."""

import json

import pytest
from shared.messaging import consumer_supervisor
from shared.metrics.ops import amqp_consumer_gauges
from shared.resilience import consumer_liveness


class FakeRedis:
    def __init__(self):
        self.hashes = {}
        self.ttl = {}

    def pipeline(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    def expire(self, key, seconds):
        self.ttl[key] = seconds

    def execute(self):
        pass

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))


@pytest.fixture(autouse=True)
def _clean_liveness():
    consumer_liveness.reset()
    yield
    consumer_liveness.reset()


def test_a_crashing_consumer_is_restarted_with_backoff():
    calls, sleeps = [], []

    def run():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("constructor blew up")
        if len(calls) == 2:
            return False  # e.g. the DB wait timed out

    consumer_supervisor.run_supervised("x", run, should_stop=lambda: len(calls) >= 3, sleep=sleeps.append)

    assert len(calls) == 3
    assert len(sleeps) == 2
    assert 0 < sleeps[0] <= 1.0 and sleeps[1] <= 2.0


def test_supervision_stops_when_asked():
    calls = []
    consumer_supervisor.run_supervised("x", lambda: calls.append(1), should_stop=lambda: True, sleep=lambda s: None)
    assert calls == []


def test_liveness_round_trips_through_redis_with_a_ttl():
    redis = FakeRedis()
    consumer_liveness.register("infrastructure-service.application-events")
    consumer_liveness.record_connect("infrastructure-service.application-events")
    consumer_liveness.record_delivery("infrastructure-service.application-events")

    consumer_liveness.publish(redis, "infrastructure-service", now=1000.0)
    rows = consumer_liveness.read(redis, "infrastructure-service")

    assert redis.ttl == {"amqp:consumer-liveness:infrastructure-service": consumer_liveness.REPORT_TTL_SECONDS}
    assert [r["queue"] for r in rows] == ["infrastructure-service.application-events"]
    assert rows[0]["connected"] is True and rows[0]["reported_at"] == 1000.0


def test_gauges_show_a_disconnected_consumer_and_its_report_age(monkeypatch):
    redis = FakeRedis()
    key = consumer_liveness.report_key("svc")
    redis.hset(key, "q.up", json.dumps({"connected": True, "reported_at": 990.0, "last_delivery_at": None,
                                        "reconnects": 2}))
    redis.hset(key, "q.down", json.dumps({"connected": False, "reported_at": 400.0, "last_delivery_at": 300.0,
                                          "reconnects": 0}))
    redis.hset(key, "q.garbage", "not json")
    monkeypatch.setattr("time.time", lambda: 1000.0)

    values = {g.name: dict(g.collect()) for g in amqp_consumer_gauges("svc", lambda: redis)}

    assert values["amqp_consumer_connected"] == {("q.down",): 0.0, ("q.up",): 1.0}
    assert values["amqp_consumer_report_age_seconds"] == {("q.down",): 600.0, ("q.up",): 10.0}
    assert values["amqp_consumer_last_delivery_age_seconds"] == {("q.down",): 700.0, ("q.up",): -1.0}
    assert values["amqp_consumer_reconnects"][("q.up",)] == 2.0


def test_publish_with_no_consumers_writes_nothing():
    redis = FakeRedis()
    consumer_liveness.publish(redis, "svc")
    assert redis.hashes == {}


def test_the_ops_metrics_endpoint_carries_the_consumer_gauges():
    from api.views.ops_metrics import gauges

    names = {g.name for g in gauges()}
    assert {"amqp_consumer_connected", "amqp_consumer_report_age_seconds"} <= names


def test_infrastructure_service_supervises_every_consumer(monkeypatch, settings):
    import sys

    from api.apps import ApiConfig

    started = []
    monkeypatch.setattr("shared.messaging.consumer_supervisor.start_supervised",
                        lambda name, run: started.append(name))
    monkeypatch.setattr(sys, "argv", ["manage.py", "run_worker"])
    monkeypatch.setenv("AMQP_CONSUMERS_ENABLED", "true")
    settings.ORGS_ENABLED = True

    ApiConfig.ready(ApiConfig.__new__(ApiConfig))

    assert set(started) == {"InfraAuthConsumer", "InfraAppConsumer", "InfraOrgConsumer"}
