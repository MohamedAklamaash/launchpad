import uuid
from unittest.mock import MagicMock

import pytest
from django.test import RequestFactory
from shared.metrics import ops
from shared.metrics.ops import OpsGauge, metrics_view, redis_lengths, render

TOKEN = "t" * 64


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    return TOKEN


def _get(view, auth=None):
    headers = {"HTTP_AUTHORIZATION": auth} if auth else {}
    return view(RequestFactory().get("/api/v1/metrics/", **headers))


def _ok_view():
    return metrics_view(lambda: [OpsGauge("things", "Things", ("kind",), lambda: [(("a",), 2.0)])])


def test_disabled_without_a_token(monkeypatch):
    monkeypatch.delenv("METRICS_TOKEN", raising=False)
    assert _get(_ok_view(), f"Bearer {TOKEN}").status_code == 404


@pytest.mark.parametrize("auth", [None, "Bearer wrong", f"Basic {TOKEN}", TOKEN])
def test_refuses_anything_but_the_bearer_token(token, auth):
    response = _get(_ok_view(), auth)
    assert response.status_code == 401
    assert response["WWW-Authenticate"] == "Bearer"


def test_serves_prometheus_text_with_the_bearer_token(token):
    response = _get(_ok_view(), f"Bearer {token}")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    body = response.content.decode()
    assert 'launchpad_things{kind="a"} 2.0' in body
    assert 'launchpad_metric_collection_errors{metric="things"} 0.0' in body


def test_a_failing_gauge_is_reported_and_does_not_break_the_scrape():
    def boom():
        raise ConnectionError("redis down")

    body = render([
        OpsGauge("broken", "Broken", ("queue",), boom),
        OpsGauge("fine", "Fine", (), lambda: [((), 1.0)]),
    ]).decode()

    assert "launchpad_fine 1.0" in body
    assert 'launchpad_metric_collection_errors{metric="broken"} 1.0' in body
    assert "launchpad_broken{" not in body


def test_redis_lengths_reads_each_key_by_its_type():
    client = MagicMock()
    client.type.side_effect = lambda key: {"q": b"list", "d": "zset", "none": "none"}[key]
    client.llen.return_value = 3
    client.zcard.return_value = 5
    assert redis_lengths(client, ["q", "d", "none"]) == [(("q",), 3.0), (("d",), 5.0), (("none",), 0.0)]


def test_amqp_dead_letter_depths_counts_a_missing_dlq_as_zero(monkeypatch):
    from pika.exceptions import ChannelClosedByBroker

    present = MagicMock()
    present.queue_declare.return_value.method.message_count = 4
    missing = MagicMock()
    missing.queue_declare.side_effect = ChannelClosedByBroker(404, "NOT_FOUND")
    missing.is_open = False
    connection = MagicMock()
    connection.channel.side_effect = [present, missing]
    monkeypatch.setattr("pika.BlockingConnection", lambda params: connection)

    samples = ops.amqp_dead_letter_depths("amqp://x", ["a.org-events", "b.org-events"])

    assert samples == [(("a.org-events.dlq",), 4.0), (("b.org-events.dlq",), 0.0)]
    connection.close.assert_called_once()


@pytest.mark.django_db
def test_application_service_gauges_count_applications_and_survive_missing_brokers(token, schema_db, monkeypatch):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.views import metrics as metrics_mod

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name="i", cloud_provider="aws", max_cpu=1, max_memory=1, code="123456789012",
    )
    for name, state in [("a", "ACTIVE"), ("b", "ACTIVE"), ("c", "FAILED")]:
        Application.objects.create(
            user=user, infrastructure=infra, name=name, project_remote_url="r",
            project_branch="main", project_commit_hash="c", status=state,
        )
    monkeypatch.setattr(metrics_mod, "_deploy_queues", lambda: [(("deployment_queue",), 7.0)])
    monkeypatch.setattr(metrics_mod, "_open_log_streams", lambda: [((), 2.0)])
    monkeypatch.setattr(metrics_mod, "amqp_dead_letter_depths", MagicMock(side_effect=OSError("no broker")))

    body = _get(metrics_mod.metrics_view, f"Bearer {token}").content.decode()

    assert 'launchpad_applications{status="ACTIVE"} 2.0' in body
    assert 'launchpad_applications{status="FAILED"} 1.0' in body
    assert 'launchpad_redis_queue_length{queue="deployment_queue"} 7.0' in body
    assert "launchpad_log_streams_open 2.0" in body
    assert 'launchpad_metric_collection_errors{metric="amqp_dead_letters"} 1.0' in body


def test_the_metrics_path_skips_jwt_auth():
    from shared.middleware.authentication import JWTAuthMiddleware

    passed = MagicMock(return_value="through")
    middleware = JWTAuthMiddleware(passed)

    assert middleware(RequestFactory().get("/api/v1/metrics/")) == "through"
