import asyncio
from typing import ClassVar
from unittest.mock import patch

import httpx
from app.core.config import settings
from app.services import proxy
from starlette.requests import Request


class _FakeResponse:
    status_code = 200
    content = b"ok"
    headers: ClassVar[httpx.Headers] = httpx.Headers()


def _make_request(headers):
    scope = {
        "type": "http",
        "method": "POST",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "query_string": b"",
        "client": ("1.2.3.4", 1234),
        "scheme": "http",
        "server": ("gw", 8000),
        "path": "/api/x",
        "root_path": "",
    }

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    return Request(scope, receive)


def test_gateway_strips_client_supplied_internal_token():
    captured = {}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, **kwargs):
            captured["headers"] = kwargs["headers"]
            return _FakeResponse()

    req = _make_request({"X-INTERNAL-TOKEN": "attacker-supplied", "host": "gw"})
    with patch.object(proxy.httpx, "AsyncClient", lambda: _FakeClient()):
        asyncio.run(proxy.proxy_request("http://svc/api/x", req))

    headers = captured["headers"]
    assert headers.get("X-INTERNAL-TOKEN") == settings.INTERNAL_API_TOKEN
    assert headers.get("x-internal-token") is None
    assert "attacker-supplied" not in headers.values()


def _forwarded_for(headers, hops):
    captured = {}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, **kwargs):
            captured["headers"] = kwargs["headers"]
            return _FakeResponse()

    req = _make_request(headers)
    with (
        patch.object(settings, "RATE_LIMIT_TRUSTED_PROXY_HOPS", hops),
        patch.object(proxy.httpx, "AsyncClient", lambda: _FakeClient()),
    ):
        asyncio.run(proxy.proxy_request("http://svc/api/x", req))
    return captured["headers"]["x-forwarded-for"]


def test_upstream_sees_the_peer_when_no_proxy_is_trusted():
    assert _forwarded_for({"x-forwarded-for": "203.0.113.9"}, hops=0) == "1.2.3.4"


def test_upstream_sees_the_real_client_behind_a_trusted_proxy():
    assert _forwarded_for({"x-forwarded-for": "203.0.113.9"}, hops=1) == "203.0.113.9"
