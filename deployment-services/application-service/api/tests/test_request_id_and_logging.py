import base64
import json
import logging
import secrets
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pika
import pytest
from django.http import HttpResponse
from django.test import RequestFactory
from shared.middleware.request_id import RequestIdMiddleware
from shared.observability.log_format import (
    REDACTED,
    JsonFormatter,
    redact_text,
    redact_value,
)
from shared.observability.request_context import (
    RequestIdFilter,
    accept_request_id,
    bound_request_id,
    get_request_id,
    run_in_job_context,
    stamp_job,
)
from shared.resilience.amqp_consumer import with_correlation_id
from shared.resilience.amqp_producer import ResilientPikaProducer

REAL_PUBLISH = ResilientPikaProducer.publish


def _record(msg, *args, exc_info=None, **extra):
    record = logging.LogRecord("api.test", logging.INFO, __file__, 1, msg, args, exc_info)
    for key, value in extra.items():
        setattr(record, key, value)
    RequestIdFilter().filter(record)
    return json.loads(JsonFormatter(service="application-service").format(record))


# ── request id ────────────────────────────────────────────────────────────────

def test_a_valid_incoming_id_is_kept_and_echoed():
    seen = {}

    def view(request):
        seen["ctx"] = get_request_id()
        return HttpResponse("ok")

    response = RequestIdMiddleware(view)(RequestFactory().get("/x", HTTP_X_REQUEST_ID="abc-123_def.456"))

    assert seen["ctx"] == "abc-123_def.456"
    assert response["X-Request-ID"] == "abc-123_def.456"
    assert get_request_id() is None


@pytest.mark.parametrize("bad", ["", "short", "has space in it", "x" * 129, 'inj"ect\nion', "ünïcode-id"])
def test_an_invalid_incoming_id_is_replaced(bad):
    assert accept_request_id(bad) != bad
    assert len(accept_request_id(bad)) == 32


def test_a_view_that_sets_its_own_request_id_header_keeps_it():
    def view(request):
        response = HttpResponse("ok")
        response["X-Request-Id"] = "view-chosen-id"
        return response

    response = RequestIdMiddleware(view)(RequestFactory().get("/x"))
    assert response["X-Request-ID"] == "view-chosen-id"


def test_published_events_carry_the_request_id_as_correlation_id():
    producer = ResilientPikaProducer.__new__(ResilientPikaProducer)
    producer.exchange, producer.name = "ex", "p"
    producer._buffer, producer._max_buffer_size = [], 10
    producer.connection = MagicMock(is_closed=False)
    producer.channel = MagicMock(is_open=True)

    with bound_request_id("req-0000-aaaa"):
        REAL_PUBLISH(producer, "k", {"a": 1})
    REAL_PUBLISH(producer, "k", {"a": 2}, pika.BasicProperties(correlation_id="caller-chosen"))

    first, second = (c.kwargs["properties"].correlation_id for c in producer.channel.basic_publish.call_args_list)
    assert first == "req-0000-aaaa"
    assert second == "caller-chosen"


def test_an_event_published_outside_a_request_still_gets_a_correlation_id():
    producer = ResilientPikaProducer.__new__(ResilientPikaProducer)
    producer.exchange, producer.name = "ex", "p"
    producer._buffer, producer._max_buffer_size = [], 10
    producer.connection = MagicMock(is_closed=False)
    producer.channel = MagicMock(is_open=True)

    REAL_PUBLISH(producer, "k", {})

    assert len(producer.channel.basic_publish.call_args.kwargs["properties"].correlation_id) == 32


def test_consumers_log_under_the_events_correlation_id():
    seen = []
    handler = with_correlation_id(lambda ch, m, props, body: seen.append(get_request_id()))

    handler(None, None, SimpleNamespace(correlation_id="evt-1234-5678"), b"{}")
    handler(None, None, SimpleNamespace(correlation_id=None), b"{}")

    assert seen[0] == "evt-1234-5678"
    assert len(seen[1]) == 32
    assert get_request_id() is None


def test_queued_jobs_carry_the_request_id_into_the_worker():
    with bound_request_id("req-job-0001"):
        job = stamp_job({"app_id": "a", "action": "deploy"})
    assert stamp_job({"action": "deploy"}) == {"action": "deploy"}

    assert run_in_job_context(job, get_request_id) == "req-job-0001"
    assert len(run_in_job_context({"action": "deploy"}, get_request_id)) == 32


def test_deploy_queue_stamps_the_enqueued_job(monkeypatch):
    from api.services.deployment_queue import DeploymentQueue

    redis = MagicMock()
    monkeypatch.setattr(DeploymentQueue, "get_redis", staticmethod(lambda: redis))
    with bound_request_id("req-enqueue-01"):
        DeploymentQueue.enqueue_deployment("app-1", "infra-1")

    pushed = json.loads(redis.rpush.call_args.args[1])
    assert pushed["request_id"] == "req-enqueue-01"


# ── JSON logs ─────────────────────────────────────────────────────────────────

def test_log_lines_are_json_with_service_level_and_request_id():
    with bound_request_id("req-log-000001"):
        entry = _record("deployed %s", "app-1", app_id="app-1")

    assert entry["msg"] == "deployed app-1"
    assert entry["level"] == "info"
    assert entry["service"] == "application-service"
    assert entry["request_id"] == "req-log-000001"
    assert entry["app_id"] == "app-1"
    assert entry["ts"].endswith("+00:00")


def test_a_log_line_outside_a_request_has_a_placeholder_id():
    assert _record("tick")["request_id"] == "-"


# ── redaction ─────────────────────────────────────────────────────────────────

def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


SECRETS = {
    "jwt": ".".join(_b64(secrets.token_bytes(n)) for n in (16, 24, 32)),
    "aws_key": "AK" + "IA" + secrets.token_hex(8).upper(),
    "github": "gh" + "p_" + secrets.token_hex(18),
    "stripe": "sk" + "_live_" + secrets.token_hex(10),
    "url_password": secrets.token_hex(8),
}
SECRETS["jwt"] = "eyJ" + SECRETS["jwt"]
PEM_BODY = secrets.token_hex(12)
PEM_LABEL = "RSA " + "PRIVATE KEY"

LEAKY_MESSAGES = [
    f"Authorization: Bearer {SECRETS['jwt']}",
    f"token is {SECRETS['jwt']}",
    f"using key {SECRETS['aws_key']} for STS",
    f"clone failed with {SECRETS['github']}",
    f"stripe call with {SECRETS['stripe']}",
    "amqp://launchpad_app:" + SECRETS["url_password"] + "@rabbitmq:5672/",
    "postgres://u:" + SECRETS["url_password"] + "@db/app",
    "pass" + "word=" + SECRETS["url_password"] + " retry=1",
    '{"client_' + 'secret": "' + SECRETS["url_password"] + '"}',
    "aws_secret_" + "access_key: " + SECRETS["url_password"],
    f"-----BEGIN {PEM_LABEL}-----\n{PEM_BODY}\n-----END {PEM_LABEL}-----",
]


@pytest.mark.parametrize("message", LEAKY_MESSAGES, ids=[f"leaky-{i}" for i in range(len(LEAKY_MESSAGES))])
def test_secrets_in_messages_never_reach_the_log_line(message):
    line = json.dumps(_record(message))
    for secret in SECRETS.values():
        assert secret not in line
    assert PEM_BODY not in line
    assert REDACTED in line


def test_secrets_in_message_args_are_redacted():
    line = json.dumps(_record("connecting to %s", "redis://:" + SECRETS["url_password"] + "@redis:6379/0"))
    assert SECRETS["url_password"] not in line


def test_sensitive_extra_fields_are_redacted_by_key_at_any_depth():
    entry = _record(
        "call", headers={"Authorization": "x", "Accept": "json"}, password=secrets.token_hex(6),
        payload={"envs": {"DB_URL": "x"}, "nested": [{"api_key": "k"}]}, app_id="keep-me",
    )

    assert entry["password"] == REDACTED
    assert entry["headers"] == {"Authorization": REDACTED, "Accept": "json"}
    assert entry["payload"]["envs"] == REDACTED
    assert entry["payload"]["nested"][0]["api_key"] == REDACTED
    assert entry["app_id"] == "keep-me"


def test_exception_text_is_redacted():
    try:
        raise RuntimeError("boom with " + SECRETS["aws_key"])
    except RuntimeError:
        entry = _record("failed", exc_info=sys.exc_info())

    assert "RuntimeError" in entry["exc"]
    assert SECRETS["aws_key"] not in entry["exc"]


def test_ordinary_text_is_left_alone():
    text = "deploy of app api finished in 42s (task arn:aws:ecs:us-east-1:123456789012:task/c/abc)"
    assert redact_text(text) == text
    assert redact_value({"status": "ACTIVE", "count": 3}) == {"status": "ACTIVE", "count": 3}
