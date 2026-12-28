"""Client-credentials token requests for both Azure trust modes.

A credentials dict carries either ARM_CLIENT_SECRET (the per-customer app, legacy) or
ARM_OIDC_TOKEN: a client assertion for Launchpad's multi-tenant app, signed with the platform
certificate for one customer tenant (aud) and short-lived. The private key never leaves this
process: Terraform's azurerm provider receives only the signed assertion (ARM_USE_OIDC), which
is useless against any other tenant. Mock-verified only.
"""
import base64
import hashlib
import time
import uuid

import jwt
from api.cloud_providers import endpoints
from api.cloud_providers.azure.platform_identity import PlatformCertificate

ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_LIFETIME_SECONDS = 300
# Terraform exchanges the same assertion whenever azurerm needs a token during one run.
TERRAFORM_ASSERTION_LIFETIME_SECONDS = 3600


def token_url(tenant_id) -> str:
    return f"{endpoints.url('azure', 'login')}/{tenant_id}/oauth2/v2.0/token"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def client_assertion(platform: PlatformCertificate, *, tenant_id, client_id, clock=time.time,
                     lifetime=ASSERTION_LIFETIME_SECONDS) -> str:
    now = int(clock())
    return jwt.encode(
        {
            "aud": token_url(tenant_id),
            "iss": client_id,
            "sub": client_id,
            "jti": str(uuid.uuid4()),
            "nbf": now,
            "iat": now,
            "exp": now + lifetime,
        },
        platform.private_key,
        algorithm="RS256",
        headers={"x5t": _b64url(hashlib.sha1(platform.der).digest())},
    )


def token_form(credentials, scope) -> dict:
    form = {"grant_type": "client_credentials", "client_id": credentials["ARM_CLIENT_ID"], "scope": scope}
    if credentials.get("ARM_OIDC_TOKEN"):
        form["client_assertion_type"] = ASSERTION_TYPE
        form["client_assertion"] = credentials["ARM_OIDC_TOKEN"]
    else:
        form["client_secret"] = credentials["ARM_CLIENT_SECRET"]
    return form
