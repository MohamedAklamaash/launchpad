import pika
import pytest
from shared.resilience.amqp import ResilientPikaProducer

_real_connect = ResilientPikaProducer.connect


def _fail_if_dialed(*args, **kwargs):
    raise AssertionError(
        "pika.BlockingConnection was invoked during a test — a real broker connection "
        "was attempted instead of going through the no_real_broker recorder"
    )


def test_connect_guard_refuses_a_real_connection_under_pytest(monkeypatch):
    monkeypatch.setattr(pika, "BlockingConnection", _fail_if_dialed)
    producer = ResilientPikaProducer(url="amqp://guest:guest@localhost:5672/", exchange="application_events")

    with pytest.raises(RuntimeError, match="under pytest"):
        _real_connect(producer)


def test_producer_publish_never_opens_a_real_connection(monkeypatch, no_real_broker):
    monkeypatch.setattr(pika, "BlockingConnection", _fail_if_dialed)

    producer = ResilientPikaProducer(url="amqp://guest:guest@localhost:5672/", exchange="application_events")
    producer.connect()
    producer.publish(routing_key="application.created", body={"id": "test-app"})

    assert len(no_real_broker) == 1
    assert no_real_broker[0].routing_key == "application.created"


@pytest.mark.django_db
def test_application_event_producer_singleton_is_covered_even_though_it_was_built_at_import_time(
    monkeypatch, no_real_broker
):
    from api.messaging.producer.producer import ApplicationEventProducer

    monkeypatch.setattr(pika, "BlockingConnection", _fail_if_dialed)

    ApplicationEventProducer.publish_application_created(
        app_id="00000000-0000-0000-0000-000000000001",
        infrastructure_id="00000000-0000-0000-0000-000000000002",
        name="test-app",
        user_id="00000000-0000-0000-0000-000000000003",
    )

    assert any(m.routing_key == "application.created" for m in no_real_broker)
