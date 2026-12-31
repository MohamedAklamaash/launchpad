import os
import re
import uuid

import pytest

DANGEROUS_CHARS = "#?/%."


@pytest.fixture(autouse=True)
def _service_urls(monkeypatch):
    for name in (
        "AUTH_SERVICE_URL", "USER_SERVICE_URL", "NOTIFICATION_SERVICE_URL",
        "INFRASTRUCTURE_SERVICE_URL", "APPLICATION_SERVICE_URL", "PAYMENT_SERVICE_URL",
    ):
        monkeypatch.setenv(name, os.environ.get(name, "http://svc:8000"))


def _all_path_params():
    from app.api.router import api_router
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(api_router)
    for path, operations in app.openapi()["paths"].items():
        for operation in operations.values():
            for param in operation.get("parameters", []):
                if param.get("in") == "path":
                    yield path, param["name"], param["schema"]


def _is_uuid(schema) -> bool:
    return schema.get("format") == "uuid"


def test_the_route_table_is_not_empty():
    assert len(list(_all_path_params())) > 20


def test_every_path_param_is_uuid_or_pattern_constrained():
    unconstrained = [
        f"{path}:{name}"
        for path, name, schema in _all_path_params()
        if not _is_uuid(schema) and not schema.get("pattern")
    ]
    assert unconstrained == [], (
        "path params must be typed uuid.UUID or carry Path(pattern=...): "
        f"{unconstrained}"
    )


def test_pattern_constraints_actually_reject_dangerous_characters():
    weak = []
    for path, name, schema in _all_path_params():
        pattern = schema.get("pattern")
        if pattern is None:
            continue
        for char in DANGEROUS_CHARS:
            if re.fullmatch(pattern, f"a{char}b"):
                weak.append(f"{path}:{name} pattern {pattern!r} allows {char!r}")
    assert weak == []


REPRESENTATIVE_ROUTES = [
    ("get", "/infrastructures/{value}"),
    ("get", "/applications/{value}"),
    ("get", "/infrastructures/018e1234-abcd-7000-8000-000000000001/databases/{value}"),
]


def _client():
    from app.api.router import api_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(api_router)
    return TestClient(app)


@pytest.mark.parametrize("method,template", REPRESENTATIVE_ROUTES)
@pytest.mark.parametrize("bad_value", ["%23", "%3F", "%2F", "%2e%2e", "not-a-uuid"])
def test_malformed_uuid_path_param_rejected_on_representative_routes(monkeypatch, method, template, bad_value):
    from app.services import proxy

    async def _fail(url, request):
        raise AssertionError(f"must not proxy a malformed id, got url={url}")

    monkeypatch.setattr(proxy, "proxy_request", _fail)
    for mod_name in ("infrastructure", "application", "database"):
        monkeypatch.setattr(f"app.api.endpoints.{mod_name}.proxy_request", _fail, raising=False)

    client = _client()
    resp = getattr(client, method)(template.format(value=bad_value))
    assert resp.status_code in (404, 422)


def test_well_formed_uuid_path_params_still_proxy(monkeypatch):
    calls = []

    async def _fake_proxy(url, request):
        calls.append(url)
        from starlette.responses import JSONResponse
        return JSONResponse({"ok": True})

    monkeypatch.setattr("app.api.endpoints.infrastructure.proxy_request", _fake_proxy)

    client = _client()
    infra_id = uuid.uuid4()
    resp = client.get(f"/infrastructures/{infra_id}")

    assert resp.status_code == 200
    assert len(calls) == 1
    assert calls[0].endswith(f"/api/v1/infrastructures/{infra_id}/")


@pytest.mark.parametrize("bad_value", ["%23", "%3F", "..%2F.."])
def test_non_uuid_user_id_still_rejects_path_breaking_characters(monkeypatch, bad_value):
    from app.services import proxy

    async def _fail(url, request):
        raise AssertionError(f"must not proxy a path-breaking user id, got url={url}")

    monkeypatch.setattr(proxy, "proxy_request", _fail)
    monkeypatch.setattr("app.api.endpoints.user.proxy_request", _fail, raising=False)

    client = _client()
    assert client.get(f"/users/{bad_value}").status_code in (404, 422)
    assert client.get(f"/notifications/user/{bad_value}").status_code == 404


def test_well_formed_non_uuid_user_id_still_proxies(monkeypatch):
    calls = []

    async def _fake_proxy(url, request):
        calls.append(url)
        from starlette.responses import JSONResponse
        return JSONResponse({"ok": True})

    monkeypatch.setattr("app.api.endpoints.user.proxy_request", _fake_proxy)

    client = _client()
    resp = client.get("/users/user_abc-123")

    assert resp.status_code == 200
    assert calls[0].endswith("/api/v1/users/user_abc-123")
