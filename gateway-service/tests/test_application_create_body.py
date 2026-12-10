"""The create body must not advertise CPU/memory defaults the proxy never applies: it forwards
the raw body, and application-service rejects a missing value."""
import json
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


def test_openapi_does_not_advertise_cpu_or_memory_defaults():
    from app.api.endpoints.application import AppCreateBody

    props = AppCreateBody.model_json_schema()["properties"]
    for field in ("alloted_cpu", "alloted_memory"):
        assert props[field].get("default") is None


def test_create_forwards_the_body_without_inventing_cpu_or_memory(monkeypatch):
    seen = {}

    async def _fake_proxy_request(url, request):
        from starlette.responses import JSONResponse
        seen["body"] = json.loads(await request.body())
        return JSONResponse({"id": "x", "name": "my-app"}, status_code=201)

    monkeypatch.setattr("app.api.endpoints.application.proxy_request", _fake_proxy_request)

    payload = {
        "name": "my-app", "infrastructure_id": "018e1234-abcd-7000-8000-000000000001",
        "project_remote_url": "https://github.com/user/repo",
    }
    resp = _client().post("/applications/", json=payload)

    assert resp.status_code == 201
    assert seen["body"] == payload
