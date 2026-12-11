"""Launchpad's OIDC issuer, public: Caddy rewrites {issuer}/.well-known/openid-configuration and
{issuer}/.well-known/jwks.json here. Only public keys and metadata; no credential is accepted."""
from fastapi import APIRouter, Request

from app.core.config import settings
from app.services.proxy import proxy_request

router = APIRouter(prefix="/oidc", tags=["OIDC issuer"])


@router.get("/openid-configuration", summary="OpenID Connect discovery document for Launchpad's issuer")
async def openid_configuration(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/oidc/openid-configuration/", request)


@router.get("/jwks", summary="Public signing keys (JWKS) for Launchpad's issuer")
async def jwks(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/oidc/jwks/", request)
