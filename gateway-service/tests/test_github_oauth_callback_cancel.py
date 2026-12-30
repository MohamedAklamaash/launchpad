"""A user who clicks Cancel at GitHub comes back with ?error=access_denied and no code;
that must land on the dashboard login page, not a bare 422."""
import os

import pytest


@pytest.fixture(autouse=True)
def _service_urls(monkeypatch):
    for name in (
        "AUTH_SERVICE_URL", "USER_SERVICE_URL", "NOTIFICATION_SERVICE_URL",
        "INFRASTRUCTURE_SERVICE_URL", "APPLICATION_SERVICE_URL", "PAYMENT_SERVICE_URL",
    ):
        monkeypatch.setenv(name, os.environ.get(name, "http://svc:8000"))


def _client():
    from app.api.router import api_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(api_router)
    return TestClient(app, follow_redirects=False)


def _stub_proxy(monkeypatch):
    calls = []

    async def _fake(url, request):
        from starlette.responses import Response
        calls.append(url)
        return Response(status_code=302, headers={"location": "https://app.example.com/auth/callback#x"})

    monkeypatch.setattr("app.api.endpoints.auth.proxy_request", _fake)
    return calls


def test_github_error_redirects_to_login_without_calling_auth_service(monkeypatch):
    monkeypatch.setattr("app.api.endpoints.auth.settings.FRONTEND_URL", "https://app.example.com/")
    calls = _stub_proxy(monkeypatch)

    resp = _client().get("/user/callback?error=access_denied&state=abc")

    assert resp.status_code == 302
    assert resp.headers["location"] == "https://app.example.com/login?error=access_denied"
    assert calls == []


def test_missing_code_without_error_redirects_to_login(monkeypatch):
    monkeypatch.setattr("app.api.endpoints.auth.settings.FRONTEND_URL", "https://app.example.com")
    _stub_proxy(monkeypatch)

    resp = _client().get("/user/callback?state=abc")

    assert resp.status_code == 302
    assert resp.headers["location"] == "https://app.example.com/login?error=access_denied"


def test_callback_with_code_is_still_proxied(monkeypatch):
    calls = _stub_proxy(monkeypatch)

    resp = _client().get("/user/callback?code=c&state=abc")

    assert resp.status_code == 302
    assert len(calls) == 1
    assert calls[0].endswith("/api/v1/user/callback")


def test_link_callback_cancel_returns_to_settings_not_login(monkeypatch):
    monkeypatch.setattr("app.api.endpoints.auth.settings.FRONTEND_URL", "https://app.example.com/")
    calls = _stub_proxy(monkeypatch)

    resp = _client().get("/user/callback/link?error=access_denied&state=abc")

    assert resp.status_code == 302
    assert resp.headers["location"] == "https://app.example.com/dashboard/settings?github_error=access_denied"
    assert calls == []


def test_link_callback_with_code_is_proxied_to_the_link_route(monkeypatch):
    calls = _stub_proxy(monkeypatch)

    resp = _client().get("/user/callback/link?code=c&state=abc")

    assert resp.status_code == 302
    assert calls[0].endswith("/api/v1/user/callback/link")
