"""API token routes: only the four public ones exist, and the introspection endpoint that
Django services call with the internal token is never reachable through the gateway."""
from app.api.router import api_router
from fastapi import FastAPI


def _routes():
    app = FastAPI()
    app.include_router(api_router, prefix="/api")
    return {(method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops}


def test_only_the_public_token_routes_are_exposed():
    token_routes = {(m, p) for m, p in _routes() if p.startswith("/api/api-tokens")}
    assert token_routes == {
        ("GET", "/api/api-tokens"),
        ("POST", "/api/api-tokens"),
        ("GET", "/api/api-tokens/self"),
        ("DELETE", "/api/api-tokens/{token_id}"),
    }


def test_introspection_is_not_routable():
    assert not any("introspect" in p for _, p in _routes())
