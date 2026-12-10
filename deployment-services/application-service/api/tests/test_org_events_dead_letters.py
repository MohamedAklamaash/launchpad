import json
import uuid
from collections import deque
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import call_command
from django.db.utils import OperationalError
from shared.messaging import dead_letters
from shared.resilience.dead_letter import (
    ORIGINAL_EXCHANGE_HEADER,
    ORIGINAL_ROUTING_KEY_HEADER,
    REASON_HEADER,
    dead_letter,
)

QUEUE = "application-service.org-events"
DLQ = f"{QUEUE}.dlq"


@pytest.fixture
def consumer():
    from api.messaging.consumers.org_events import OrgEventConsumer
    from api.repositories.organization import OrganizationRepository

    c = OrgEventConsumer.__new__(OrgEventConsumer)
    c.org_repo = OrganizationRepository()
    c._retry_counts = {}
    return c


def _deliver(consumer, routing_key, body: bytes):
    ch = MagicMock()
    method = SimpleNamespace(delivery_tag=7, routing_key=routing_key, exchange="org.events")
    consumer.callback(ch, method, SimpleNamespace(correlation_id="cid", headers=None), body)
    return ch


def _published(ch):
    kwargs = ch.basic_publish.call_args.kwargs
    return kwargs["exchange"], kwargs["body"], kwargs["properties"].headers


def test_dead_letter_keeps_the_body_and_records_where_it_came_from():
    ch = MagicMock()
    method = SimpleNamespace(delivery_tag=3, routing_key="org.membership.removed", exchange="org.events")
    properties = SimpleNamespace(correlation_id="c1", headers={"x-trace": "t"}, content_type=None)

    dead_letter(ch, method, properties, b"raw", queue=QUEUE, reason="x" * 500)

    ch.exchange_declare.assert_called_once_with(exchange=DLQ, exchange_type="fanout", durable=True)
    ch.queue_bind.assert_called_once_with(queue=DLQ, exchange=DLQ, routing_key="")
    exchange, body, headers = _published(ch)
    assert (exchange, body) == (DLQ, b"raw")
    assert headers[ORIGINAL_EXCHANGE_HEADER] == "org.events"
    assert headers[ORIGINAL_ROUTING_KEY_HEADER] == "org.membership.removed"
    assert len(headers[REASON_HEADER]) == 200
    assert headers["x-trace"] == "t"
    assert ch.basic_publish.call_args.kwargs["properties"].delivery_mode == 2
    ch.basic_ack.assert_called_once_with(delivery_tag=3)


def test_dead_letter_does_not_ack_when_the_publish_fails():
    ch = MagicMock()
    ch.basic_publish.side_effect = RuntimeError("channel closed")
    method = SimpleNamespace(delivery_tag=3, routing_key="org.created", exchange="org.events")

    with pytest.raises(RuntimeError):
        dead_letter(ch, method, SimpleNamespace(correlation_id=None), b"{}", queue=QUEUE, reason="r")

    ch.basic_ack.assert_not_called()


@pytest.mark.django_db
def test_a_malformed_removal_lands_in_the_dlq_with_its_reason(consumer):
    body = json.dumps({"payload": {"organization_id": str(uuid.uuid4()), "version": 4}}).encode()

    ch = _deliver(consumer, "org.membership.removed", body)

    exchange, published_body, headers = _published(ch)
    assert exchange == DLQ and published_body == body
    assert headers[REASON_HEADER] == "org.membership.removed missing account_id"
    ch.basic_ack.assert_called_once_with(delivery_tag=7)


@pytest.mark.django_db
def test_a_permanent_apply_failure_is_dead_lettered_not_dropped(consumer):
    consumer.org_repo = MagicMock()
    consumer.org_repo.remove_membership.side_effect = ValueError("bad row")
    body = json.dumps({"payload": {
        "organization_id": str(uuid.uuid4()), "account_id": str(uuid.uuid4()), "version": 2,
    }}).encode()

    ch = _deliver(consumer, "org.membership.removed", body)

    _, _, headers = _published(ch)
    assert headers[REASON_HEADER] == "apply failed: ValueError"
    ch.basic_nack.assert_not_called()


@pytest.mark.django_db
def test_a_transient_database_error_is_requeued_not_dead_lettered(consumer):
    consumer.org_repo = MagicMock()
    consumer.org_repo.remove_membership.side_effect = OperationalError("db down")
    body = json.dumps({"payload": {
        "organization_id": str(uuid.uuid4()), "account_id": str(uuid.uuid4()), "version": 2,
    }}).encode()

    ch = _deliver(consumer, "org.membership.removed", body)

    ch.basic_nack.assert_called_once_with(delivery_tag=7, requeue=True)
    ch.basic_publish.assert_not_called()


@pytest.mark.django_db
def test_a_payload_that_is_not_an_object_is_dead_lettered(consumer):
    ch = _deliver(consumer, "org.created", b'["not", "an", "event"]')
    _, _, headers = _published(ch)
    assert headers[REASON_HEADER] == "org event payload is not an object"


class FakeChannel:
    def __init__(self, letters):
        self.queue = deque(letters)
        self.unacked = {}
        self.published = []
        self.tag = 0

    def basic_get(self, queue, auto_ack):
        assert queue == DLQ
        if not self.queue:
            return None, None, None
        self.tag += 1
        letter = self.queue.popleft()
        self.unacked[self.tag] = letter
        return SimpleNamespace(delivery_tag=self.tag), letter[0], letter[1]

    def basic_nack(self, delivery_tag, requeue):
        assert requeue
        self.queue.append(self.unacked.pop(delivery_tag))

    def basic_ack(self, delivery_tag):
        self.unacked.pop(delivery_tag)

    def basic_publish(self, exchange, routing_key, body, properties):
        self.published.append((exchange, routing_key, body, properties.headers))

    def queue_purge(self, queue):
        count = len(self.queue)
        self.queue.clear()
        return SimpleNamespace(method=SimpleNamespace(message_count=count))


def _letter(org_id, routing_key="org.membership.removed", reason="r"):
    headers = {
        ORIGINAL_EXCHANGE_HEADER: "org.events", ORIGINAL_ROUTING_KEY_HEADER: routing_key,
        REASON_HEADER: reason, "x-trace": "t",
    }
    properties = SimpleNamespace(headers=headers, content_type="application/json", correlation_id="c")
    return properties, json.dumps({"payload": {"organization_id": org_id}}).encode()


def test_peek_lists_letters_and_leaves_them_queued():
    channel = FakeChannel([_letter("o1", reason="first"), _letter("o2", reason="second")])

    seen = dead_letters.peek(channel, QUEUE, limit=10)

    assert [(s.organization_id, s.reason) for s in seen] == [("o1", "first"), ("o2", "second")]
    assert len(channel.queue) == 2 and not channel.unacked


def test_replay_republishes_to_the_original_exchange_without_dead_letter_headers():
    channel = FakeChannel([_letter("o1"), _letter("o2", routing_key="org.created")])

    assert dead_letters.replay(channel, QUEUE, limit=10) == 2

    assert [(p[0], p[1]) for p in channel.published] == [
        ("org.events", "org.membership.removed"), ("org.events", "org.created"),
    ]
    assert channel.published[0][3] == {"x-trace": "t"}
    assert not channel.queue and not channel.unacked


def test_replay_stops_at_a_letter_with_no_origin_and_keeps_it():
    properties = SimpleNamespace(headers={}, content_type=None, correlation_id=None)
    channel = FakeChannel([(properties, b"{}"), _letter("o1")])

    assert dead_letters.replay(channel, QUEUE, limit=10) == 0
    assert len(channel.queue) == 2 and not channel.published


def test_purge_empties_the_dlq():
    channel = FakeChannel([_letter("o1"), _letter("o2")])
    assert dead_letters.purge(channel, QUEUE) == 2


def test_inspect_dlq_org_events_reports_depth_and_letters():
    channel = FakeChannel([_letter("o1", reason="missing account_id")])
    channel.queue_declare = lambda queue, passive: SimpleNamespace(
        method=SimpleNamespace(message_count=len(channel.queue)),
    )
    connection = MagicMock()
    connection.channel.return_value = channel
    out = StringIO()

    with patch.object(dead_letters.pika, "BlockingConnection", return_value=connection):
        call_command("inspect_dlq", "--org-events", stdout=out)

    text = out.getvalue()
    assert f"{DLQ}: 1 message(s)" in text
    assert "org.membership.removed org=o1 reason=missing account_id" in text
    connection.close.assert_called_once()
