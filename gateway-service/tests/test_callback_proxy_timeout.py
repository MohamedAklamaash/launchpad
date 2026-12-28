"""The onboarding and policy-refresh callbacks are posted once by a customer-run script whose token is
single-use. infrastructure-service proves the new cloud access synchronously (AssumeRoleWithWebIdentity
with IAM eventual-consistency retries), which has taken just over 10 s on a real account, so the gateway
must not answer 504 for them at the default 10 s upstream timeout."""
import os

import httpx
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


ONBOARDING = {"infra_id": "018e1234-abcd-7000-8000-000000000001", "account_id": "123456789012",
              "onboarding_token": "t" * 32}
REFRESH = {"infra_id": "018e1234-abcd-7000-8000-000000000001", "account_id": "123456789012",
           "api_key": "k" * 32, "policy_version": 14}


@pytest.mark.parametrize("path,body", [("/infrastructures/onboarding/callback", ONBOARDING),
                                       ("/infrastructures/policy-refresh/callback", REFRESH)])
def test_callbacks_are_proxied_with_the_long_timeout(monkeypatch, path, body):
    from app.services.proxy import CALLBACK_TIMEOUT, DEFAULT_TIMEOUT

    seen = {}

    async def _fake_proxy_request(url, request, timeout=DEFAULT_TIMEOUT):
        from starlette.responses import JSONResponse
        seen["timeout"] = timeout
        return JSONResponse({"url": url})

    monkeypatch.setattr("app.api.endpoints.infrastructure.proxy_request", _fake_proxy_request)
    resp = _client().post(path, json=body)
    assert resp.status_code == 200, resp.text
    assert seen["timeout"] == CALLBACK_TIMEOUT > 10


def test_reissue_token_keeps_the_default_timeout(monkeypatch):
    from app.services.proxy import DEFAULT_TIMEOUT

    seen = {}

    async def _fake_proxy_request(url, request, timeout=DEFAULT_TIMEOUT):
        from starlette.responses import JSONResponse
        seen["timeout"] = timeout
        return JSONResponse({"url": url})

    monkeypatch.setattr("app.api.endpoints.infrastructure.proxy_request", _fake_proxy_request)
    _client().post("/infrastructures/018e1234-abcd-7000-8000-000000000001/reissue-token")
    assert seen["timeout"] == DEFAULT_TIMEOUT == 10.0


def test_proxy_request_passes_the_timeout_to_httpx(monkeypatch):
    from app.services.proxy import proxy_request
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    seen = {}

    async def _fake_request(self, method, url, **kwargs):
        seen["timeout"] = kwargs["timeout"]
        return httpx.Response(202, json={"status": "accepted"}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.AsyncClient, "request", _fake_request)
    app = FastAPI()

    @app.post("/cb")
    async def cb(request: Request):
        return await proxy_request("http://svc:8000/x", request, timeout=90.0)

    assert TestClient(app).post("/cb", json={}).status_code == 202
    assert seen["timeout"] == 90.0


def test_the_nuke_plan_dry_run_is_proxied_with_the_long_timeout(monkeypatch):
    """A bring-your-own cluster in agent mode answers each listing call through the agent's long
    poll; the dry run took over 10 s on a real cluster and the dialog showed a 504 for a plan that
    finished."""
    from app.services.proxy import DEFAULT_TIMEOUT, PLAN_TIMEOUT

    seen = {}

    async def _fake_proxy_request(url, request, timeout=DEFAULT_TIMEOUT):
        from starlette.responses import JSONResponse
        seen["timeout"] = timeout
        return JSONResponse({"url": url})

    monkeypatch.setattr("app.api.endpoints.infrastructure.proxy_request", _fake_proxy_request)
    resp = _client().get("/infrastructures/018e1234-abcd-7000-8000-000000000001/nuke/plan")
    assert resp.status_code == 200, resp.text
    assert seen["timeout"] == PLAN_TIMEOUT > 10
