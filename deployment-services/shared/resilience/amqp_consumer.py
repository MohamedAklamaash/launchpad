import logging
import os
import random
import time
from collections.abc import Callable, Sequence

import pika

from shared.observability.request_context import bound_request_id
from shared.resilience import consumer_liveness
from shared.resilience.dead_letter import declare_dead_letter_queue

logger = logging.getLogger("resilience")

DEFAULT_HEARTBEAT_SECONDS = 60
BACKOFF_INITIAL_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 60.0
# A connection that consumed for this long counts as healthy: the next failure starts the
# backoff over instead of continuing to double from wherever it was.
STABLE_CONNECTION_SECONDS = 60.0


def heartbeat_seconds() -> int:
    try:
        return max(0, int(os.environ.get("AMQP_HEARTBEAT_SECONDS", DEFAULT_HEARTBEAT_SECONDS)))
    except ValueError:
        return DEFAULT_HEARTBEAT_SECONDS


def next_backoff(previous: float) -> float:
    return min(previous * 2, BACKOFF_MAX_SECONDS) if previous else BACKOFF_INITIAL_SECONDS


def jittered(delay: float) -> float:
    return random.uniform(delay / 2, delay)


def with_correlation_id(callback: Callable) -> Callable:
    def handle(channel, method, properties, body):
        with bound_request_id(getattr(properties, "correlation_id", None)):
            return callback(channel, method, properties, body)

    return handle


class ResilientPikaConsumer:
    """Consumes one queue forever: any connection, channel or callback error, and a broker-side
    cancel, end the current connection and reconnect with jittered exponential backoff."""

    def __init__(
        self,
        url: str,
        exchange: str,
        queue: str,
        routing_key: str | Sequence[str],
        name: str = "consumer",
        prefetch_count: int = 1,
        dead_letter_queue: bool = False,
    ):
        self.url = url
        self.exchange = exchange
        self.queue = queue
        self.routing_keys = (routing_key,) if isinstance(routing_key, str) else tuple(routing_key)
        self.name = name
        self.prefetch_count = prefetch_count
        self.dead_letter_queue = dead_letter_queue
        self.connection: pika.BlockingConnection | None = None
        self.channel = None
        self._should_stop = False

    @property
    def routing_key(self) -> str:
        return self.routing_keys[0]

    def start(self, callback: Callable):
        backoff = 0.0
        consumer_liveness.register(self.queue)
        while not self._should_stop:
            started = time.monotonic()
            try:
                self._connect_and_consume(callback)
                reason = "consumer cancelled by the broker"
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                if not self._should_stop:
                    logger.exception(f"AMQP Consumer [{self.name}] connection lost")
            finally:
                self._close_quietly()
                consumer_liveness.record_disconnect(self.queue)
            if self._should_stop:
                break
            if time.monotonic() - started >= STABLE_CONNECTION_SECONDS:
                backoff = 0.0
            backoff = next_backoff(backoff)
            delay = jittered(backoff)
            logger.warning(f"AMQP Consumer [{self.name}] reconnecting in {delay:.1f}s ({reason})")
            time.sleep(delay)

    def _on_message(self, callback: Callable) -> Callable:
        handle = with_correlation_id(callback)

        def on_message(channel, method, properties, body):
            consumer_liveness.record_delivery(self.queue)
            return handle(channel, method, properties, body)

        return on_message

    def _connect_and_consume(self, callback: Callable):
        parameters = pika.URLParameters(self.url)
        parameters.heartbeat = heartbeat_seconds()
        parameters.blocked_connection_timeout = 300
        self.connection = pika.BlockingConnection(parameters)
        self.channel = self.connection.channel()

        self.channel.exchange_declare(exchange=self.exchange, exchange_type="topic", durable=True)
        self.channel.queue_declare(queue=self.queue, durable=True, exclusive=False, auto_delete=False)
        for routing_key in self.routing_keys:
            self.channel.queue_bind(queue=self.queue, exchange=self.exchange, routing_key=routing_key)

        if self.dead_letter_queue:
            declare_dead_letter_queue(self.channel, self.queue)

        self.channel.basic_qos(prefetch_count=self.prefetch_count)
        self.channel.basic_consume(queue=self.queue, on_message_callback=self._on_message(callback), auto_ack=False)

        consumer_liveness.record_connect(self.queue)
        logger.info(
            f"AMQP Consumer [{self.name}] started — "
            f"exchange={self.exchange} queue={self.queue} routing_keys={','.join(self.routing_keys)}"
        )
        self.channel.start_consuming()

    def _close_quietly(self):
        connection, self.connection, self.channel = self.connection, None, None
        if connection is not None and not connection.is_closed:
            try:
                connection.close()
            except Exception:  # noqa: S110 - best-effort teardown, the connection is being discarded either way
                pass

    def stop(self):
        self._should_stop = True
        if self.channel:
            try:
                self.channel.stop_consuming()
            except Exception:  # noqa: S110 - best-effort teardown, the connection is being discarded either way
                pass
        self._close_quietly()
