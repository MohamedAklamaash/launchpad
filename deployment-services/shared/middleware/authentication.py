import logging
import uuid

import jwt
from django.conf import settings
from django.http import JsonResponse

from shared.errors.exception import HttpError
from shared.utils.jwt import decode_jwt
from shared.utils.org_id import personal_org_id

logger = logging.getLogger(__name__)

EXCLUDED_PREFIXES = ["/admin", "/static/", "/favicon.ico", "/health", "/api/v1/healthz", "/api/v1/liveness", "/api/v1/readiness", "/api/v1/docs", "/api/v1/schema", "/api/v1/webhooks/", "/api/v1/builds/context/"]

EXEMPT_EXACT_PATHS = [
    "/api/v1/metrics/",
    "/api/v1/admin/kill-switch/",
    "/api/v1/infrastructures/onboarding/callback/", "/api/v1/infrastructures/policy-refresh/callback/",
    "/api/v1/infrastructures/consent/callback/",
    "/api/v1/infrastructures/nuke/customer-report/",
    "/api/v1/infrastructures/agents/k8s/poll/", "/api/v1/infrastructures/agents/k8s/result/",
    "/api/v1/internal/infrastructures/agent-relay/",
    "/api/v1/oidc/openid-configuration/", "/api/v1/oidc/jwks/",
    "/api/v1/payments/webhook/", "/api/v1/payments/success/", "/api/v1/payments/cancel/",
    "/api/v1/internal/custom-domains/attach/", "/api/v1/internal/custom-domains/detach/",
    "/api/v1/internal/custom-domains/disable-for-application/",
    "/api/v1/internal/infrastructures/exit-status/",
    "/api/v1/internal/infrastructures/cluster-access/",
    "/api/v1/internal/infrastructures/runtime-operation/",
    "/api/v1/internal/infrastructures/session-credentials/",
    "/api/v1/internal/applications/nuke/",
    "/api/v1/internal/applications/teardown-inventory/",
    "/api/v1/internal/applications/mirror/",
]

class JWTAuthMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.path == "/"
            or any(request.path.startswith(prefix) for prefix in EXCLUDED_PREFIXES)
            or request.path in EXEMPT_EXACT_PATHS
            or request.path + "/" in EXEMPT_EXACT_PATHS
        ):
            return self.get_response(request)

        try:
            auth_header = request.headers.get("Authorization")
            logger.debug("Authorization header present: %s", bool(auth_header))
            if not auth_header:
                raise HttpError("Authorization header is required", status_code=401)

            if not auth_header.startswith("Bearer "):
                raise HttpError("Invalid authorization header", status_code=401)

            token = auth_header.split(" ", 1)[1]
            request.user = decode_jwt(token, settings.JWT_SECRET)

            if settings.ORGS_ENABLED:
                org_id = getattr(request.user, "org_id", None)
                if org_id:
                    try:
                        resolved_org_id = str(uuid.UUID(str(org_id)))
                    except (ValueError, AttributeError, TypeError):
                        raise HttpError("Invalid organization scope", status_code=401)
                else:
                    try:
                        resolved_org_id = str(personal_org_id(request.user.id))
                    except (ValueError, AttributeError, TypeError):
                        raise HttpError("Invalid organization scope", status_code=401)

                request.user.org_id = resolved_org_id
                request.user.payload["org_id"] = resolved_org_id

        except HttpError as e:
            return JsonResponse(
                {"message": e.message, "details": e.details},
                status=e.status_code
            )
        except jwt.PyJWTError:
            return JsonResponse(
                {"message": "Invalid or expired token", "details": None},
                status=401
            )
        except Exception:
            logger.exception("Unexpected error in JWTAuthMiddleware")
            return JsonResponse({"message": "Internal Server Error"}, status=500)

        return self.get_response(request)
