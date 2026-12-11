"""Public OpenID Connect discovery and JWKS for Launchpad's issuer (api/services/oidc_issuer.py).

Served at {issuer}/.well-known/openid-configuration and {issuer}/.well-known/jwks.json (Caddy
rewrites them to the gateway's /api/oidc/*). They carry public keys only; minting is internal.
404 when the issuer is not configured, 503 (no detail) when it is configured but unreadable.
"""
import logging

from api.services import oidc_issuer
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


def _respond(build):
    if not oidc_issuer.configured():
        return JsonResponse({"error": "Not found"}, status=404, headers={"Cache-Control": "no-store"})
    try:
        body = build()
    except oidc_issuer.OidcIssuerError as e:
        logger.error("OIDC issuer misconfigured: %s", e)
        return JsonResponse({"error": "Issuer unavailable"}, status=503, headers={"Cache-Control": "no-store"})
    return JsonResponse(body, headers={
        "Cache-Control": f"public, max-age={oidc_issuer.CACHE_MAX_AGE_SECONDS}",
        "X-Content-Type-Options": "nosniff",
    })


@csrf_exempt
@require_GET
def openid_configuration(request):
    return _respond(oidc_issuer.discovery_document)


@csrf_exempt
@require_GET
def jwks(request):
    return _respond(oidc_issuer.jwks)
