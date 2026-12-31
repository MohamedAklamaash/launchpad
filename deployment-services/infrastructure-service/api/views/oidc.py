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
