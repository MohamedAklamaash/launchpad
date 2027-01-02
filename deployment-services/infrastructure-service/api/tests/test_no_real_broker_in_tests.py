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
    producer = ResilientPikaProducer(url="amqp://guest:guest@localhost:5672/", exchange="infrastructure.events")

    with pytest.raises(RuntimeError, match="under pytest"):
        _real_connect(producer)


def test_producer_publish_never_opens_a_real_connection(monkeypatch, no_real_broker):
    monkeypatch.setattr(pika, "BlockingConnection", _fail_if_dialed)

    producer = ResilientPikaProducer(url="amqp://guest:guest@localhost:5672/", exchange="infrastructure.events")
    producer.connect()
    producer.publish(routing_key="infrastructure.created", body={"id": "test-infra"})

    assert len(no_real_broker) == 1
    assert no_real_broker[0].routing_key == "infrastructure.created"


def test_infra_producer_singleton_is_covered_even_though_it_was_built_at_import_time(monkeypatch, no_real_broker):
    from api.messaging.producer.producer import infra_producer

    monkeypatch.setattr(pika, "BlockingConnection", _fail_if_dialed)

    infra_producer.publish_infra_created(user_id="00000000-0000-0000-0000-000000000001", infra_id="test-infra")

    assert any(m.routing_key == "infrastructure.created" for m in no_real_broker)


@pytest.mark.django_db
def test_onboarding_callback_does_not_touch_the_real_broker(monkeypatch, no_real_broker):
    import sys
    import types
    import uuid
    from unittest.mock import MagicMock, patch

    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.views.infrastructure import infrastructure_onboarding_callback
    from rest_framework.test import APIRequestFactory

    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr(pika, "BlockingConnection", _fail_if_dialed)
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)

    try:
        user = User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="tester",
        )
        infra = Infrastructure.objects.create(
            user=user, name="infra", cloud_provider="aws",
            code="123456789012",
        )
        token = infra.issue_onboarding_token()

        factory = APIRequestFactory()
        request = factory.post(
            "/api/v1/infrastructures/onboarding/callback/",
            {"infra_id": str(infra.id), "account_id": "123456789012", "onboarding_token": token},
            format="json",
        )

        with patch("api.cloud_providers.aws.authenticate.authenticate_infrastructure") as mock_auth, \
             patch("api.services.infra_queue.InfraQueue"):
            mock_auth.return_value = None
            response = infrastructure_onboarding_callback(request)
    finally:
        if previous is not None:
            sys.modules["api.services.infra_queue"] = previous
        else:
            sys.modules.pop("api.services.infra_queue", None)

    assert response.status_code == 202
    assert any(m.routing_key == "infrastructure.created" for m in no_real_broker)
