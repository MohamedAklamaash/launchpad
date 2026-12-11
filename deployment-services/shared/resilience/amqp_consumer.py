import logging
import time
from collections.abc import Callable

import pika

from shared.observability.request_context import bound_request_id
from shared.resilience.dead_letter import declare_dead_letter_queue

logger = logging.getLogger("resilience")


def with_correlation_id(callback: Callable) -> Callable:
    def handle(channel, method, properties, body):
        with bound_request_id(getattr(properties, "correlation_id", None)):
            return callback(channel, method, properties, body)

    return handle


class ResilientPikaConsumer:
    def __init__(
        self,
        url: str,
        exchange: str,
        queue: str,
        routing_key: str,
        name: str = "consumer",
        prefetch_count: int = 1,
        dead_letter_queue: bool = False,
    ):
        self.url = url
        self.exchange = exchange
        self.queue = queue
        self.routing_key = routing_key
        self.name = name
        self.prefetch_count = prefetch_count
        self.dead_letter_queue = dead_letter_queue
        self.connection: pika.BlockingConnection | None = None
        self.channel = None
        self._should_stop = False

    def start(self, callback: Callable):
        backoff = 5
        while not self._should_stop:
            try:
                self._connect_and_consume(callback)
                backoff = 5
            except Exception:
                if self._should_stop:
                    break
                logger.exception(
                    f"AMQP Consumer [{self.name}] error, reconnecting in {backoff}s...",
                )
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def _connect_and_consume(self, callback: Callable):
        parameters = pika.URLParameters(self.url)
        parameters.heartbeat = 600
        parameters.blocked_connection_timeout = 300
        self.connection = pika.BlockingConnection(parameters)
        self.channel = self.connection.channel()

        self.channel.exchange_declare(
            exchange=self.exchange,
            exchange_type="topic",
            durable=True,
        )

        self.channel.queue_declare(
            queue=self.queue,
            durable=True,
            exclusive=False,
            auto_delete=False,
        )

        self.channel.queue_bind(
            queue=self.queue,
            exchange=self.exchange,
            routing_key=self.routing_key,
        )

        if self.dead_letter_queue:
            declare_dead_letter_queue(self.channel, self.queue)

        self.channel.basic_qos(prefetch_count=self.prefetch_count)

        self.channel.basic_consume(
            queue=self.queue,
            on_message_callback=with_correlation_id(callback),
            auto_ack=False,
        )

        logger.info(
            f"AMQP Consumer [{self.name}] started — "
            f"exchange={self.exchange} queue={self.queue} routing_key={self.routing_key}"
        )
        self.channel.start_consuming()

    def stop(self):
        self._should_stop = True
        if self.channel:
            try:
                self.channel.stop_consuming()
            except Exception:  # noqa: S110 - best-effort teardown, the connection is being discarded either way
                pass
        if self.connection and not self.connection.is_closed:
            try:
                self.connection.close()
            except Exception:  # noqa: S110 - best-effort teardown, the connection is being discarded either way
                pass
