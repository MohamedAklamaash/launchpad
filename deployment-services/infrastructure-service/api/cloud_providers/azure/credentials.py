"""Client-credentials token requests for both Azure trust modes.

A credentials dict carries either ARM_CLIENT_SECRET (the per-customer app, legacy) or
ARM_CLIENT_CERTIFICATE (Launchpad's multi-tenant app: a base64 PKCS#12 bundle, also the form
Terraform's azurerm provider reads). The certificate form signs a short JWT assertion for the
customer's tenant, so the token endpoint never receives a secret. Mock-verified only.
"""
import base64
import hashlib
import time
import uuid

import jwt
from api.cloud_providers.azure.platform_identity import PlatformCertificate
from cryptography.hazmat.primitives.serialization import NoEncryption, pkcs12

LOGIN = "https://login.microsoftonline.com"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_LIFETIME_SECONDS = 300


def token_url(tenant_id) -> str:
    return f"{LOGIN}/{tenant_id}/oauth2/v2.0/token"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def pkcs12_bundle(platform: PlatformCertificate) -> str:
    bundle = pkcs12.serialize_key_and_certificates(
        b"launchpad", platform.private_key, platform.certificate, None, NoEncryption(),
    )
    return base64.b64encode(bundle).decode()


def _open_bundle(bundle_b64: str) -> PlatformCertificate:
    key, certificate, _ = pkcs12.load_key_and_certificates(base64.b64decode(bundle_b64), None)
    return PlatformCertificate(private_key=key, certificate=certificate)


def client_assertion(platform: PlatformCertificate, *, tenant_id, client_id, clock=time.time) -> str:
    now = int(clock())
    return jwt.encode(
        {
            "aud": token_url(tenant_id),
            "iss": client_id,
            "sub": client_id,
            "jti": str(uuid.uuid4()),
            "nbf": now,
            "iat": now,
            "exp": now + ASSERTION_LIFETIME_SECONDS,
        },
        platform.private_key,
        algorithm="RS256",
        headers={"x5t": _b64url(hashlib.sha1(platform.der).digest())},
    )


def token_form(credentials, scope, *, clock=time.time) -> dict:
    form = {"grant_type": "client_credentials", "client_id": credentials["ARM_CLIENT_ID"], "scope": scope}
    if credentials.get("ARM_CLIENT_CERTIFICATE"):
        form["client_assertion_type"] = ASSERTION_TYPE
        form["client_assertion"] = client_assertion(
            _open_bundle(credentials["ARM_CLIENT_CERTIFICATE"]),
            tenant_id=credentials["ARM_TENANT_ID"], client_id=credentials["ARM_CLIENT_ID"], clock=clock,
        )
    else:
        form["client_secret"] = credentials["ARM_CLIENT_SECRET"]
    return form
