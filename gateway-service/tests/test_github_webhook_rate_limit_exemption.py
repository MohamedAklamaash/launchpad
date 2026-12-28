"""GitHub delivers from a small IP pool and never retries a 429; the per-app HMAC is the
control on the webhook route, so the per-IP limiter must skip it."""
from constants import is_rate_limit_exempt


def test_github_webhook_is_exempt():
    assert is_rate_limit_exempt("POST", "/api/webhooks/github/018e1234-abcd-7000-8000-000000000001") is True


def test_other_webhook_like_paths_are_not_exempt():
    assert is_rate_limit_exempt("POST", "/api/webhooks/other/1") is False
    assert is_rate_limit_exempt("POST", "/api/applications/webhooks/github/1") is False


def _webhook_client(monkeypatch, called):
    from app.api.endpoints import application as application_module
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from starlette.responses import Response

    async def _fake_proxy(url, request):
        called["body"] = await request.body()
        return Response(content=b'{"status":"pong"}', status_code=200)

    monkeypatch.setattr(application_module, "proxy_request", _fake_proxy)
    app = FastAPI()
    app.include_router(application_module.webhook_router)
    return TestClient(app)


APP = "018e1234-abcd-7000-8000-000000000001"


def test_a_body_over_the_django_limit_is_refused_with_413_and_not_forwarded(monkeypatch):
    from app.core.config import settings

    called = {}
    client = _webhook_client(monkeypatch, called)
    resp = client.post(f"/webhooks/github/{APP}", content=b"x" * (settings.WEBHOOK_MAX_BODY_BYTES + 1))
    assert (resp.status_code, resp.json()) == (413, {"error": "Payload too large"})
    assert called == {}


def test_a_body_at_the_limit_is_forwarded_byte_for_byte(monkeypatch):
    from app.core.config import settings

    called = {}
    client = _webhook_client(monkeypatch, called)
    body = b"y" * settings.WEBHOOK_MAX_BODY_BYTES
    resp = client.post(f"/webhooks/github/{APP}", content=body)
    assert resp.status_code == 200
    assert called["body"] == body
