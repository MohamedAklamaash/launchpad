from app.core import rate_limiter
from app.core.config import settings
from starlette.requests import Request


def _request(peer, xff=None):
    headers = [(b"x-forwarded-for", xff.encode())] if xff is not None else []
    scope = {
        "type": "http",
        "method": "GET",
        "headers": headers,
        "query_string": b"",
        "client": (peer, 1234),
        "scheme": "http",
        "server": ("gw", 8000),
        "path": "/api/x",
    }
    return Request(scope)


def test_uses_peer_ip_when_no_trusted_proxy(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_TRUSTED_PROXY_HOPS", 0)
    req = _request("10.0.0.5", xff="203.0.113.9, 10.0.0.5")
    assert rate_limiter._client_ip(req) == "10.0.0.5"


def test_reads_client_from_xff_behind_one_proxy(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_TRUSTED_PROXY_HOPS", 1)
    req = _request("10.0.0.5", xff="203.0.113.9")
    assert rate_limiter._client_ip(req) == "203.0.113.9"


def test_falls_back_to_peer_when_xff_shorter_than_hops(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_TRUSTED_PROXY_HOPS", 2)
    req = _request("10.0.0.5", xff="203.0.113.9")
    assert rate_limiter._client_ip(req) == "10.0.0.5"


class _Pipeline:
    def __init__(self, count, ttl):
        self._result = [count, ttl]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def incr(self, key):
        pass

    def ttl(self, key):
        pass

    async def execute(self):
        return self._result


class _Redis:
    def __init__(self, count, ttl):
        self.count, self.ttl = count, ttl

    def pipeline(self):
        return _Pipeline(self.count, self.ttl)

    async def expire(self, key, seconds):
        pass


def _limited_response(monkeypatch, ttl):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(settings, "MAX_USER_REQUESTS", 5)
    monkeypatch.setattr(main.rate_limiter, "redis", _Redis(count=6, ttl=ttl))
    return TestClient(main.app).get("/api/infrastructures/")


def test_429_carries_retry_after_from_the_window_ttl(monkeypatch):
    response = _limited_response(monkeypatch, ttl=42)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "42"
    assert response.json() == {"message": "Too Many Requests"}


def test_429_retry_after_falls_back_to_the_window_when_ttl_is_unknown(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_WINDOW_SECONDS", 300)
    response = _limited_response(monkeypatch, ttl=-1)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "300"
