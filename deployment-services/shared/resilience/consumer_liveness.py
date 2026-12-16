"""In-process liveness of this process's AMQP consumers, keyed by queue.

Consumers run in the worker containers while /api/v1/metrics/ is served by gunicorn, so this
state is only useful once a reporter publishes it somewhere both can reach; on its own it lets
tests and the reporter see when each queue last connected, delivered and disconnected."""

import threading
import time
from dataclasses import dataclass, replace

_lock = threading.Lock()


@dataclass(frozen=True)
class ConsumerState:
    queue: str
    connected: bool = False
    last_connect_at: float | None = None
    last_delivery_at: float | None = None
    last_disconnect_at: float | None = None
    reconnects: int = 0


_states: dict[str, ConsumerState] = {}


def register(queue: str) -> None:
    with _lock:
        _states.setdefault(queue, ConsumerState(queue))


def record_connect(queue: str) -> None:
    with _lock:
        state = _states.get(queue, ConsumerState(queue))
        reconnects = state.reconnects + (1 if state.last_connect_at is not None else 0)
        _states[queue] = replace(state, connected=True, last_connect_at=time.time(), reconnects=reconnects)


def record_delivery(queue: str) -> None:
    with _lock:
        state = _states.get(queue, ConsumerState(queue))
        _states[queue] = replace(state, last_delivery_at=time.time())


def record_disconnect(queue: str) -> None:
    with _lock:
        state = _states.get(queue, ConsumerState(queue))
        _states[queue] = replace(state, connected=False, last_disconnect_at=time.time())


def snapshot() -> list[ConsumerState]:
    with _lock:
        return sorted(_states.values(), key=lambda s: s.queue)


def reset() -> None:
    with _lock:
        _states.clear()


# ── cross-process report: the worker writes, the gunicorn metrics endpoint reads ──

REPORT_TTL_SECONDS = 600


def report_key(service: str) -> str:
    return f"amqp:consumer-liveness:{service}"


def publish(client, service: str, now: float | None = None) -> None:
    import json

    states = snapshot()
    if not states:
        return
    now = time.time() if now is None else now
    key = report_key(service)
    with client.pipeline() as pipe:
        for state in states:
            pipe.hset(key, state.queue, json.dumps({**state.__dict__, "reported_at": now}))
        pipe.expire(key, REPORT_TTL_SECONDS)
        pipe.execute()


def read(client, service: str) -> list[dict]:
    import json

    rows = []
    for queue, raw in sorted((client.hgetall(report_key(service)) or {}).items()):
        try:
            row = json.loads(raw)
        except (TypeError, ValueError):
            continue
        rows.append({**row, "queue": queue.decode() if isinstance(queue, bytes) else queue})
    return rows
