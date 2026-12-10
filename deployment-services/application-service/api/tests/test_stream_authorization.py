from types import SimpleNamespace

import pytest
from shared.sse.authorization import (
    ACCESS_REVOKED,
    AUTHORIZATION_UNAVAILABLE,
    TOKEN_EXPIRED,
    StreamAuthorization,
    token_expires_at,
)


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _auth(recheck, clock, expires_at=None, interval=30):
    return StreamAuthorization(recheck, expires_at=expires_at, interval_seconds=interval, clock=clock)


def test_recheck_runs_only_once_per_interval():
    calls, clock = [], Clock()
    auth = _auth(lambda: calls.append(1), clock)

    assert auth.revoked_reason() is None and calls == []
    clock.now += 30
    assert auth.revoked_reason() is None and calls == [1]
    clock.now += 10
    assert auth.revoked_reason() is None and calls == [1]
    clock.now += 20
    auth.revoked_reason()
    assert calls == [1, 1]


@pytest.mark.parametrize("error", [LookupError("gone"), PermissionError("demoted")])
def test_lost_access_is_access_revoked(error):
    clock = Clock()

    def recheck():
        raise error

    auth = _auth(recheck, clock, interval=0)
    assert auth.revoked_reason() == ACCESS_REVOKED


def test_a_failing_recheck_closes_the_stream_rather_than_keeping_it_open():
    def recheck():
        raise RuntimeError("database down")

    assert _auth(recheck, Clock(), interval=0).revoked_reason() == AUTHORIZATION_UNAVAILABLE


def test_token_expiry_wins_without_waiting_for_the_interval():
    clock = Clock()
    auth = _auth(lambda: None, clock, expires_at=1005.0, interval=3600)
    assert auth.revoked_reason() is None
    clock.now = 1005.0
    assert auth.revoked_reason() == TOKEN_EXPIRED


@pytest.mark.parametrize("user,expected", [
    (SimpleNamespace(payload={"exp": 1700000000}), 1700000000.0),
    (SimpleNamespace(payload={"exp": True}), None),
    (SimpleNamespace(payload={"exp": "1700000000"}), None),
    (SimpleNamespace(payload={}), None),
    (SimpleNamespace(), None),
])
def test_token_expires_at_reads_only_a_numeric_exp(user, expected):
    assert token_expires_at(user) == expected
