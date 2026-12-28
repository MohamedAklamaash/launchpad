"""Real run (lp-real-e2e): after a worker restart the dead worker's deployment lock blocked the app for the
full lock TTL. The TTL only has to outlive a few missed heartbeats; the heartbeat keeps the lock alive while
a job runs, and must survive a transient Redis error, or a short TTL would hand the app to a second worker."""
import threading
from unittest.mock import MagicMock

import pytest

from api.services import deployment_lock


def _lock(monkeypatch, renew):
    monkeypatch.setattr(deployment_lock.redis, "Redis", lambda connection_pool=None: MagicMock())
    lock = deployment_lock.DeploymentLock()
    lock._renew_script = renew
    return lock


def test_default_ttl_is_short_and_renewed_several_times_within_it(monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_LOCK_TIMEOUT", raising=False)
    monkeypatch.delenv("DEPLOYMENT_LOCK_HEARTBEAT_SECONDS", raising=False)
    lock = _lock(monkeypatch, MagicMock())

    assert lock.lock_timeout == 90
    assert lock.heartbeat_interval == 30
    lock.acquire("app", "w1")
    lock.redis_client.set.assert_called_once_with("deployment:lock:app", "w1", nx=True, ex=90)
    lock.release("app", "w1")


@pytest.mark.parametrize("timeout, heartbeat, expected", [("300", None, 100), ("300", "200", 100), ("90", "10", 10)])
def test_heartbeat_never_exceeds_a_third_of_the_ttl(monkeypatch, timeout, heartbeat, expected):
    monkeypatch.setenv("DEPLOYMENT_LOCK_TIMEOUT", timeout)
    if heartbeat is None:
        monkeypatch.delenv("DEPLOYMENT_LOCK_HEARTBEAT_SECONDS", raising=False)
    else:
        monkeypatch.setenv("DEPLOYMENT_LOCK_HEARTBEAT_SECONDS", heartbeat)
    assert _lock(monkeypatch, MagicMock()).heartbeat_interval == expected


def test_heartbeat_survives_a_transient_redis_error_and_stops_only_when_the_lock_is_lost(monkeypatch):
    outcomes = iter([ConnectionError("redis away"), 1, 1, 0])
    renewals = []

    def renew(keys, args):
        outcome = next(outcomes)
        renewals.append(args)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    lock = _lock(monkeypatch, renew)
    stop = threading.Event()
    lock._heartbeat_loop("app", "w1", stop, interval=0.001)

    assert len(renewals) == 4, "the loop must keep renewing after the error and stop on the lost lock"
    assert renewals[0] == ["w1", lock.lock_timeout]


def test_stop_event_ends_the_heartbeat_without_touching_redis(monkeypatch):
    renew = MagicMock()
    lock = _lock(monkeypatch, renew)
    stop = threading.Event()
    stop.set()
    lock._heartbeat_loop("app", "w1", stop, interval=0.001)
    renew.assert_not_called()
