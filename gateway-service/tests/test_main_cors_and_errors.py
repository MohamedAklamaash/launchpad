import importlib

import pytest
from fastapi.testclient import TestClient


def _load_main(monkeypatch, cors_origins=None):
    # A developer's local .env may set DEBUG=True, which makes Starlette answer 500s with a
    # traceback page instead of the generic handler. Production is DEBUG=False (check-env.sh).
    monkeypatch.setenv("DEBUG", "False")
    if cors_origins is None:
        monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("CORS_ALLOW_ORIGINS", cors_origins)
    import app.core.config as config_mod
    importlib.reload(config_mod)
    import main
    return importlib.reload(main)


def _allowed_origin(client, origin):
    response = client.options(
        "/health",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    return response.headers.get("access-control-allow-origin")


def test_cors_defaults_to_the_two_localhost_origins(monkeypatch):
    client = TestClient(_load_main(monkeypatch).app)
    assert _allowed_origin(client, "http://localhost:3000") == "http://localhost:3000"
    assert _allowed_origin(client, "http://localhost:3001") == "http://localhost:3001"
    assert _allowed_origin(client, "https://evil.example") is None


def test_cors_origins_come_from_env_comma_list(monkeypatch):
    main = _load_main(monkeypatch, " https://app.example.com , https://admin.example.com ,")
    client = TestClient(main.app)
    assert _allowed_origin(client, "https://app.example.com") == "https://app.example.com"
    assert _allowed_origin(client, "https://admin.example.com") == "https://admin.example.com"
    assert _allowed_origin(client, "http://localhost:3000") is None


@pytest.fixture
def client_with_boom_route(monkeypatch):
    main = _load_main(monkeypatch)

    @main.app.get("/boom-test")
    async def boom():
        raise RuntimeError("secret upstream detail postgres://user:pw@db")

    return TestClient(main.app, raise_server_exceptions=False)


def test_unhandled_exception_returns_generic_body(client_with_boom_route):
    response = client_with_boom_route.get("/boom-test")
    assert response.status_code == 500
    assert response.json() == {"message": "Internal Server Error"}
    assert "secret" not in response.text
