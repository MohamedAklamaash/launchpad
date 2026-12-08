"""Repeated upstream response headers (two Set-Cookie when auth-service clears the OAuth
state cookie) must reach the browser as separate headers, not one ", "-joined value."""
import asyncio
from unittest.mock import patch

import httpx
from app.services import proxy
from starlette.requests import Request


def _request():
    scope = {
        "type": "http",
        "method": "GET",
        "headers": [(b"host", b"gw")],
        "query_string": b"",
        "client": ("1.2.3.4", 1234),
        "scheme": "http",
        "server": ("gw", 8000),
        "path": "/api/user/callback",
        "root_path": "",
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive)


def test_multiple_set_cookie_headers_are_forwarded_separately():
    upstream = httpx.Response(
        302,
        headers=[
            ("set-cookie", "gh_oauth_state=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT"),
            ("set-cookie", "__Host-gh_oauth_state=; Path=/; Secure"),
            ("location", "https://app.example.com/auth/callback"),
        ],
        content=b"",
    )

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, **kwargs):
            return upstream

    with patch.object(proxy.httpx, "AsyncClient", lambda: _FakeClient()):
        response = asyncio.run(proxy.proxy_request("http://auth/x", _request()))

    assert response.headers.getlist("set-cookie") == [
        "gh_oauth_state=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        "__Host-gh_oauth_state=; Path=/; Secure",
    ]
    assert response.headers["location"] == "https://app.example.com/auth/callback"
