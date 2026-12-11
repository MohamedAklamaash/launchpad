"""The issuer's public discovery and JWKS routes: proxied unauthenticated and never rate limited
(AWS STS fetches them from many addresses), and the Caddyfiles map /.well-known/* onto them."""
from pathlib import Path

import pytest
from constants import is_rate_limit_exempt

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("path", ["/api/oidc/openid-configuration", "/api/oidc/jwks"])
def test_issuer_routes_are_rate_limit_exempt(path):
    assert is_rate_limit_exempt("GET", path)


def test_other_routes_stay_rate_limited():
    assert not is_rate_limit_exempt("GET", "/api/infrastructures/capabilities")


def test_issuer_routes_proxy_to_infrastructure_service(monkeypatch):
    monkeypatch.setenv("INFRASTRUCTURE_SERVICE_URL", "http://svc:8000")
    from app.api.router import api_router
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(api_router, prefix="/api")
    paths = app.openapi()["paths"]
    assert set(paths["/api/oidc/openid-configuration"]) == {"get"}
    assert set(paths["/api/oidc/jwks"]) == {"get"}


@pytest.mark.parametrize("caddyfile", ["Caddyfile", "Caddyfile.tunnel"])
def test_caddy_serves_well_known_issuer_paths_from_the_gateway(caddyfile):
    text = (ROOT / "deploy" / "ec2" / caddyfile).read_text()
    for public, internal in (("/.well-known/openid-configuration", "/api/oidc/openid-configuration"),
                             ("/.well-known/jwks.json", "/api/oidc/jwks")):
        block = text.split(f"handle {public} {{", 1)[1].split("\n\t}", 1)[0]
        assert f"rewrite * {internal}" in block
        assert "reverse_proxy gateway:8000" in block
    assert "handle /.well-known/*" not in text
