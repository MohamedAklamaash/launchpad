"""Production bug (2026-12): the infrastructure-service.application-events consumer connected
once and returned on the first error, so a broker drop (CONNECTION_FORCED) left the queue with
0 consumers until a container restart and infrastructure delete 409'd on a stale Application
mirror. Every consumer now sits on ResilientPikaConsumer, which reconnects forever."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pika.exceptions
import pytest
from shared.resilience import amqp_consumer, consumer_liveness
from shared.resilience.amqp_consumer import ResilientPikaConsumer


class FakeChannel:
    def __init__(self, connection):
        self.connection = connection
        self.bindings = []
        self.on_message = None

    def exchange_declare(self, **kwargs):
        pass

    def queue_declare(self, **kwargs):
        self.connection.declared.append(kwargs)

    def queue_bind(self, **kwargs):
        self.bindings.append(kwargs["routing_key"])

    def basic_qos(self, **kwargs):
        pass

    def basic_consume(self, queue, on_message_callback, auto_ack):
        self.on_message = on_message_callback

    def start_consuming(self):
        self.connection.script.pop(0)(self)

    def stop_consuming(self):
        pass


class FakeConnection:
    instances: list  # set per test by the broker fixture

    def __init__(self, script):
        self.script = script
        self.declared = []
        self.is_closed = False
        self.channels = []
        FakeConnection.instances.append(self)

    def channel(self):
        channel = FakeChannel(self)
        self.channels.append(channel)
        return channel

    def close(self):
        self.is_closed = True


@pytest.fixture
def broker(monkeypatch):
    """Each pika.BlockingConnection(...) gets the next behaviour for its start_consuming()."""
    FakeConnection.instances = []
    consumer_liveness.reset()
    behaviours = []
    sleeps = []

    def connect(_params):
        if not behaviours:
            raise AssertionError("unexpected extra connection")
        behaviour = behaviours.pop(0)
        if isinstance(behaviour, Exception):
            raise behaviour
        return FakeConnection([behaviour])

    monkeypatch.setattr(amqp_consumer.pika, "BlockingConnection", connect)
    monkeypatch.setattr(amqp_consumer.time, "sleep", sleeps.append)
    return SimpleNamespace(behaviours=behaviours, sleeps=sleeps)


def _consumer(**kwargs):
    defaults = {"url": "amqp://guest:guest@localhost/", "exchange": "application_events",
                "queue": "q", "routing_key": ("a.created", "a.deleted"), "name": "test"}
    return ResilientPikaConsumer(**{**defaults, **kwargs})


def test_reconnects_after_the_broker_forces_the_connection_closed(broker):
    consumer = _consumer()
    delivered = []

    def drop(_channel):
        raise pika.exceptions.ConnectionClosedByBroker(320, "CONNECTION_FORCED - repro")

    def deliver_then_stop(channel):
        channel.on_message(channel, SimpleNamespace(delivery_tag=1, routing_key="a.created"), SimpleNamespace(), b"{}")
        consumer._should_stop = True

    broker.behaviours += [drop, deliver_then_stop]
    consumer.start(lambda ch, method, props, body: delivered.append(method.routing_key))

    assert delivered == ["a.created"]
    assert len(FakeConnection.instances) == 2
    assert all(c.is_closed for c in FakeConnection.instances), "the dead connection is closed before reconnecting"
    assert len(broker.sleeps) == 1 and broker.sleeps[0] <= amqp_consumer.BACKOFF_INITIAL_SECONDS
    state = consumer_liveness.snapshot()[0]
    assert state.queue == "q" and state.reconnects == 1 and state.last_delivery_at is not None


def test_keeps_retrying_with_capped_backoff_while_the_broker_is_down(broker):
    consumer = _consumer()
    refused = [pika.exceptions.AMQPConnectionError("refused") for _ in range(9)]

    def stop(_channel):
        consumer._should_stop = True

    broker.behaviours += [*refused, stop]
    consumer.start(MagicMock())

    assert len(broker.sleeps) == 9
    assert max(broker.sleeps) <= amqp_consumer.BACKOFF_MAX_SECONDS
    assert broker.sleeps[-1] >= amqp_consumer.BACKOFF_MAX_SECONDS / 2, "backoff grows to the cap"


def test_a_broker_side_cancel_is_a_reconnect_not_a_silent_exit(broker):
    consumer = _consumer()

    def cancelled(_channel):
        return None

    def stop(_channel):
        consumer._should_stop = True

    broker.behaviours += [cancelled, stop]
    consumer.start(MagicMock())

    assert len(FakeConnection.instances) == 2
    assert len(broker.sleeps) == 1


def test_binds_every_routing_key_without_changing_queue_arguments(broker):
    consumer = _consumer()

    def stop(_channel):
        consumer._should_stop = True

    broker.behaviours.append(stop)
    consumer.start(MagicMock())

    connection = FakeConnection.instances[0]
    assert connection.channels[0].bindings == ["a.created", "a.deleted"]
    assert connection.declared == [{"queue": "q", "durable": True, "exclusive": False, "auto_delete": False}]


def test_heartbeat_defaults_to_sixty_seconds_and_is_configurable(monkeypatch):
    monkeypatch.delenv("AMQP_HEARTBEAT_SECONDS", raising=False)
    assert amqp_consumer.heartbeat_seconds() == 60
    monkeypatch.setenv("AMQP_HEARTBEAT_SECONDS", "30")
    assert amqp_consumer.heartbeat_seconds() == 30
    monkeypatch.setenv("AMQP_HEARTBEAT_SECONDS", "junk")
    assert amqp_consumer.heartbeat_seconds() == 60


def test_application_event_consumer_rides_the_resilient_consumer():
    from api.messaging.consumer.application_consumer import (
        QUEUE_NAME,
        ApplicationEventConsumer,
    )

    consumer = ApplicationEventConsumer("amqp://guest:guest@localhost/")

    assert isinstance(consumer.consumer, ResilientPikaConsumer)
    assert consumer.consumer.queue == QUEUE_NAME == "infrastructure-service.application-events"
    assert consumer.consumer.exchange == "application_events"
    assert set(consumer.consumer.routing_keys) == {
        "application.created", "application.updated", "application.deleted",
    }
