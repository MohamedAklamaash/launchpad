import json
import logging
import os
from typing import Any

import pika

from shared.observability.request_context import get_request_id, new_request_id

logger = logging.getLogger("resilience")


class ResilientPikaProducer:
    def __init__(self, url: str, exchange: str, exchange_type: str = "topic", name: str = "producer"):
        self.url = url
        self.exchange = exchange
        self.exchange_type = exchange_type
        self.name = name
        self.connection: pika.BlockingConnection | None = None
        self.channel: pika.adapters.blocking_connection.BlockingChannel | None = None
        self._buffer = []
        self._max_buffer_size = 100

    def connect(self):
        if "PYTEST_CURRENT_TEST" in os.environ:
            raise RuntimeError(
                f"ResilientPikaProducer[{self.name}].connect() was called while running "
                "under pytest. Tests must never open a connection to a real broker — "
                "patch ResilientPikaProducer.connect/publish (see each service's root "
                "conftest.py `no_real_broker` fixture) instead of exercising this method "
                "for real."
            )
        if self.connection and not self.connection.is_closed:
            return

        parameters = pika.URLParameters(self.url)
        parameters.heartbeat = 600
        parameters.blocked_connection_timeout = 300
        self.connection = pika.BlockingConnection(parameters)
        self.channel = self.connection.channel()

        self.channel.exchange_declare(
            exchange=self.exchange,
            exchange_type=self.exchange_type,
            durable=True,
        )

        self.channel.confirm_delivery()

        logger.info(f"AMQP Producer [{self.name}] connected to {self.exchange}")
        self._flush_buffer()

    def declare_queue(self, queue: str, routing_key: str):
        if not self.channel:
            raise RuntimeError(f"AMQP Producer [{self.name}] declare_queue called before connect()")

        self.channel.queue_declare(
            queue=queue,
            durable=True,
            exclusive=False,
            auto_delete=False,
        )
        self.channel.queue_bind(
            queue=queue,
            exchange=self.exchange,
            routing_key=routing_key,
        )

    def _is_connected(self) -> bool:
        return bool(
            self.connection
            and not self.connection.is_closed
            and self.channel
            and self.channel.is_open
        )

    def publish(self, routing_key: str, body: Any, properties: pika.BasicProperties | None = None):
        if not properties:
            properties = pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
            )
        if not properties.correlation_id:
            properties.correlation_id = get_request_id() or new_request_id()

        serialized = json.dumps(body) if not isinstance(body, (str, bytes)) else body

        if not self._is_connected():
            logger.warning(
                f"AMQP Producer [{self.name}] not connected — buffering message",
                extra={"routing_key": routing_key},
            )
            if len(self._buffer) >= self._max_buffer_size:
                logger.warning(
                    f"AMQP Producer [{self.name}] buffer full — dropping oldest message"
                )
                self._buffer.pop(0)
            self._buffer.append((routing_key, serialized, properties))
            try:
                self.connect()
            except Exception as e:
                logger.exception(
                    f"AMQP Producer [{self.name}] reconnect failed — message buffered",
                    extra={"error": str(e)},
                )
                return

        try:
            self.channel.basic_publish(
                exchange=self.exchange,
                routing_key=routing_key,
                body=serialized,
                properties=properties,
            )
        except Exception as e:
            logger.exception(
                f"AMQP Producer [{self.name}] publish failed — buffering for retry",
                extra={"routing_key": routing_key, "error": str(e)},
            )
            self._buffer.append((routing_key, serialized, properties))
            try:
                self.close()
            except Exception:  # noqa: S110 - best-effort teardown, the connection is being discarded either way
                pass

    def _flush_buffer(self):
        if not self._buffer:
            return
        logger.info(f"AMQP Producer [{self.name}] flushing {len(self._buffer)} buffered messages")
        to_flush = self._buffer[:]
        self._buffer = []
        for rk, body, props in to_flush:
            self.publish(rk, body, props)

    def close(self):
        if self.connection and not self.connection.is_closed:
            try:
                self.connection.close()
            except Exception:  # noqa: S110 - best-effort teardown, the connection is being discarded either way
                pass
        self.connection = None
        self.channel = None
