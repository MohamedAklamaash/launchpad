from uuid import UUID

from fastapi import APIRouter, Request

from app.core.config import settings
from app.services.proxy import proxy_request

router = APIRouter(prefix="/api-tokens", tags=["API tokens"])


@router.get("", summary="List the caller's API tokens (session credential only)",
            description="Behind API_TOKENS_ENABLED (auth-service); 404 when off. Never returns a secret or hash.")
async def list_api_tokens(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/api-tokens", request)


@router.post("", status_code=201, summary="Create an API token (session credential only)",
             description="The secret is in this response only. Scopes: read, deploy. Expiry 1-365 days, default 90.")
async def create_api_token(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/api-tokens", request)


@router.get("/self", summary="Describe the API token used for this request",
            description="Authenticated by the token itself: its scope, expiry, owner and organization role.")
async def describe_api_token(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/api-tokens/self", request)


@router.delete("/{token_id}", status_code=204, summary="Revoke an API token (session credential only)")
async def revoke_api_token(token_id: UUID, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/api-tokens/{token_id}", request)
