"""Runs each AMQP consumer in a thread that never gives up.

ResilientPikaConsumer already reconnects on broker errors, but a consumer can still end: its
constructor raises, the DB wait times out, or a bug escapes the loop. Before this, the thread
just logged and exited and the queue sat at 0 consumers until a restart. A supervised consumer
is restarted with jittered exponential backoff whatever way it ends, and the process reports
every consumer's liveness to Redis so the gunicorn /api/v1/metrics/ endpoint and doctor.sh can
see it (consumers run in the worker containers)."""

import logging
import threading
import time
from collections.abc import Callable

from shared.resilience import consumer_liveness
from shared.resilience.amqp_consumer import (
    STABLE_CONNECTION_SECONDS,
    jittered,
    next_backoff,
)

logger = logging.getLogger("resilience")

LIVENESS_REPORT_SECONDS = 30

_reporter_lock = threading.Lock()
_reporter_started = False


def run_supervised(name: str, run: Callable[[], object], *, should_stop: Callable[[], bool] = lambda: False,
                   sleep: Callable[[float], None] = time.sleep) -> None:
    backoff = 0.0
    while not should_stop():
        started = time.monotonic()
        try:
            run()
            logger.error(f"AMQP consumer {name} stopped on its own; restarting it")
        except Exception:
            logger.exception(f"AMQP consumer {name} crashed; restarting it")
        if should_stop():
            return
        if time.monotonic() - started >= STABLE_CONNECTION_SECONDS:
            backoff = 0.0
        backoff = next_backoff(backoff)
        sleep(jittered(backoff))


def start_supervised(name: str, run: Callable[[], object]) -> threading.Thread:
    thread = threading.Thread(target=run_supervised, args=(name, run), name=name, daemon=True)
    thread.start()
    start_liveness_reporter()
    return thread


def _report_forever(service: str) -> None:
    from shared.ratelimit.budget import _redis

    while True:
        try:
            consumer_liveness.publish(_redis(), service)
        except Exception as exc:
            logger.warning(f"AMQP consumer liveness report failed: {type(exc).__name__}: {exc}")
        time.sleep(LIVENESS_REPORT_SECONDS)


def start_liveness_reporter() -> None:
    global _reporter_started
    with _reporter_lock:
        if _reporter_started:
            return
        _reporter_started = True
    from django.conf import settings

    service = getattr(settings, "SERVICE_NAME", "") or "unknown-service"
    threading.Thread(target=_report_forever, args=(service,), name="AmqpLivenessReporter", daemon=True).start()
