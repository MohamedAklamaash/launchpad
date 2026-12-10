import json
from collections.abc import Callable
from dataclasses import dataclass

import pika
from pika.exceptions import ChannelClosedByBroker

from shared.resilience.dead_letter import (
    ORIGINAL_EXCHANGE_HEADER,
    ORIGINAL_ROUTING_KEY_HEADER,
    REASON_HEADER,
    dead_letter_queue_name,
)

DEAD_LETTER_HEADERS = (ORIGINAL_EXCHANGE_HEADER, ORIGINAL_ROUTING_KEY_HEADER, REASON_HEADER)


@dataclass(frozen=True)
class DeadLetter:
    routing_key: str
    exchange: str
    reason: str
    organization_id: str | None
    body: bytes


def _describe(properties, body: bytes) -> DeadLetter:
    headers = dict(properties.headers or {})
    organization_id = None
    try:
        payload = json.loads(body).get("payload") or {}
        organization_id = payload.get("organization_id") if isinstance(payload, dict) else None
    except (ValueError, AttributeError, UnicodeDecodeError):
        pass
    return DeadLetter(
        routing_key=str(headers.get(ORIGINAL_ROUTING_KEY_HEADER, "")),
        exchange=str(headers.get(ORIGINAL_EXCHANGE_HEADER, "")),
        reason=str(headers.get(REASON_HEADER, "")),
        organization_id=organization_id,
        body=body,
    )


def dead_letter_depth(channel, queue: str) -> int:
    try:
        result = channel.queue_declare(queue=dead_letter_queue_name(queue), passive=True)
    except ChannelClosedByBroker:
        return 0
    return result.method.message_count


def peek(channel, queue: str, limit: int) -> list[DeadLetter]:
    name = dead_letter_queue_name(queue)
    seen, tags = [], []
    for _ in range(limit):
        method, properties, body = channel.basic_get(queue=name, auto_ack=False)
        if method is None:
            break
        tags.append(method.delivery_tag)
        seen.append(_describe(properties, body))
    for tag in tags:
        channel.basic_nack(delivery_tag=tag, requeue=True)
    return seen


def replay(channel, queue: str, limit: int) -> int:
    name = dead_letter_queue_name(queue)
    replayed = 0
    for _ in range(limit):
        method, properties, body = channel.basic_get(queue=name, auto_ack=False)
        if method is None:
            break
        letter = _describe(properties, body)
        if not letter.exchange or not letter.routing_key:
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
            break
        headers = {k: v for k, v in (properties.headers or {}).items() if k not in DEAD_LETTER_HEADERS}
        channel.basic_publish(
            exchange=letter.exchange,
            routing_key=letter.routing_key,
            body=body,
            properties=pika.BasicProperties(
                content_type=properties.content_type,
                correlation_id=properties.correlation_id,
                delivery_mode=2,
                headers=headers or None,
            ),
        )
        channel.basic_ack(delivery_tag=method.delivery_tag)
        replayed += 1
    return replayed


def purge(channel, queue: str) -> int:
    return channel.queue_purge(queue=dead_letter_queue_name(queue)).method.message_count


def run_dead_letter_command(
    rabbitmq_url: str, queue: str, *, write: Callable[[str], None],
    do_replay: bool = False, do_purge: bool = False, limit: int = 50,
) -> None:
    connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    try:
        channel = connection.channel()
        name = dead_letter_queue_name(queue)
        depth = dead_letter_depth(channel, queue)
        write(f"{name}: {depth} message(s)")
        if depth == 0:
            return
        if do_purge:
            write(f"Purged {purge(channel, queue)} message(s)")
            return
        if do_replay:
            write(f"Replayed {replay(channel, queue, min(limit, depth))} message(s) to their original exchange")
            return
        for i, letter in enumerate(peek(channel, queue, limit)):
            write(
                f"  [{i}] {letter.routing_key or '?'} org={letter.organization_id or '?'} "
                f"reason={letter.reason or '?'}"
            )
    finally:
        connection.close()
