import uuid
from unittest.mock import MagicMock

import pytest
from django.test import RequestFactory


@pytest.mark.django_db
def test_infrastructure_gauges_count_rows_and_report_unreachable_brokers(monkeypatch):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.views import ops_metrics

    monkeypatch.setenv("METRICS_TOKEN", "m" * 64)
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    for _ in range(2):
        infra = Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1.0, max_memory=2.0,
        )
        Environment.objects.create(infrastructure=infra, status="ACTIVE")
    redis = MagicMock()
    redis.type.return_value = "list"
    redis.llen.return_value = 1
    monkeypatch.setattr(ops_metrics, "_redis", lambda: redis)
    monkeypatch.setattr(ops_metrics, "amqp_dead_letter_depths", MagicMock(side_effect=OSError("no broker")))

    request = RequestFactory().get("/api/v1/metrics/", HTTP_AUTHORIZATION="Bearer " + "m" * 64)
    body = ops_metrics.ops_metrics_view(request).content.decode()

    assert 'launchpad_infrastructures{cloud_provider="aws",compute_type="ecs_fargate"} 2.0' in body
    assert 'launchpad_environments{status="ACTIVE"} 2.0' in body
    assert 'launchpad_redis_queue_length{queue="infra:provision"} 1.0' in body
    assert 'launchpad_metric_collection_errors{metric="amqp_dead_letters"} 1.0' in body
