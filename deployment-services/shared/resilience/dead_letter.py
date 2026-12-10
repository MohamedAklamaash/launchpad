import logging

import pika

logger = logging.getLogger("resilience")

ORIGINAL_EXCHANGE_HEADER = "x-original-exchange"
ORIGINAL_ROUTING_KEY_HEADER = "x-original-routing-key"
REASON_HEADER = "x-dead-letter-reason"
MAX_REASON_LENGTH = 200


def dead_letter_queue_name(queue: str) -> str:
    return f"{queue}.dlq"


def declare_dead_letter_queue(channel, queue: str) -> str:
    name = dead_letter_queue_name(queue)
    channel.exchange_declare(exchange=name, exchange_type="fanout", durable=True)
    channel.queue_declare(queue=name, durable=True, exclusive=False, auto_delete=False)
    channel.queue_bind(queue=name, exchange=name, routing_key="")
    return name


def dead_letter(channel, method, properties, body: bytes, *, queue: str, reason: str) -> None:
    headers = dict(getattr(properties, "headers", None) or {})
    headers[ORIGINAL_EXCHANGE_HEADER] = getattr(method, "exchange", "") or ""
    headers[ORIGINAL_ROUTING_KEY_HEADER] = method.routing_key
    headers[REASON_HEADER] = reason[:MAX_REASON_LENGTH]
    channel.basic_publish(
        exchange=declare_dead_letter_queue(channel, queue),
        routing_key="",
        body=body,
        properties=pika.BasicProperties(
            content_type=getattr(properties, "content_type", None) or "application/json",
            correlation_id=getattr(properties, "correlation_id", None),
            delivery_mode=2,
            headers=headers,
        ),
    )
    channel.basic_ack(delivery_tag=method.delivery_tag)
    logger.warning(
        "message moved to %s: %s", dead_letter_queue_name(queue), headers[REASON_HEADER],
        extra={"routing_key": method.routing_key},
    )
