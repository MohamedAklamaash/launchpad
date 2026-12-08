"""FastAPI matches routes in registration order, so /infrastructures/capabilities must be
declared before /infrastructures/{infra_id} or the path parameter captures "capabilities"
as an infrastructure id and the dashboard silently gets a 404 (or someone else's infra).
"""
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
    return TestClient(app)


def test_capabilities_resolves_to_capabilities_not_an_infra_lookup(monkeypatch):
    """Route order, tested by behavior so it does not depend on FastAPI's internal route
    objects. If /infrastructures/{infra_id} were registered first it would capture
    "capabilities", fail UUID validation and answer 422 instead of proxying."""
    calls = []

    async def _fake_proxy(url, request):
        calls.append(url)
        from starlette.responses import JSONResponse
        return JSONResponse({"ok": True})

    monkeypatch.setattr("app.api.endpoints.infrastructure.proxy_request", _fake_proxy)

    resp = _client().get("/infrastructures/capabilities")

    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    assert calls[0].rstrip("/").endswith("/capabilities"), calls[0]
