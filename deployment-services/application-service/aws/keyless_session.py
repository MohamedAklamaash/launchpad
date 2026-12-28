"""Temporary AWS credentials for keyless (web identity) infrastructures.

Only infrastructure-service holds Launchpad's OIDC signing key, so it alone can call
sts:AssumeRoleWithWebIdentity. This client asks its internal session-credentials broker
(X-INTERNAL-TOKEN, never routed by the gateway) and never sees the signing key or a token.
"""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

PATH = "/api/v1/internal/infrastructures/session-credentials/"
WEB_IDENTITY = "web_identity"
_FIELDS = ("access_key_id", "secret_access_key", "session_token", "expiration")


class KeylessSessionError(Exception):
    def __init__(self, message, status_code=None, code=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def uses_keyless_trust(infrastructure) -> bool:
    identity = getattr(infrastructure, "provider_identity", None)
    return isinstance(identity, dict) and identity.get("trust_mode") == WEB_IDENTITY


def needs_platform_aws_keys(infrastructure) -> bool:
    """Only an AWS infrastructure still on external_id trust is reached with Launchpad's own IAM
    user keys. Keyless AWS goes through the session broker, and every other provider (Google
    Cloud, Azure, bring-your-own Kubernetes) never touches platform AWS at all."""
    provider = str(getattr(infrastructure, "cloud_provider", "") or "").lower()
    return provider == "aws" and not uses_keyless_trust(infrastructure)


def fetch_session_credentials(infrastructure, *, purpose="runtime", duration_seconds=3600, policy=None) -> dict:
    from shared.resilience.http_client import ResilientHttpClient

    client = ResilientHttpClient(
        name="InfrastructureServiceSessionCredentialsClient", base_url=settings.INFRASTRUCTURE_SERVICE_URL,
        timeout=15,
    )
    body = {"infrastructure_id": str(infrastructure.id), "purpose": purpose, "duration_seconds": duration_seconds}
    if policy:
        body["policy"] = policy
    try:
        response = client.post(PATH, json=body, headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN,
                                                     "X-Session-Broker-Token": settings.SESSION_BROKER_TOKEN},
                               timeout=(2, 30))
    except Exception as exc:
        raise KeylessSessionError(
            f"infrastructure-service unreachable for AWS credentials: {type(exc).__name__}") from None
    try:
        payload = response.json()
    except Exception:
        payload = {}
    if response.status_code != 200:
        reason = payload.get("error") if isinstance(payload, dict) else None
        raise KeylessSessionError(reason or f"AWS credentials refused (HTTP {response.status_code})",
                                  status_code=response.status_code,
                                  code=payload.get("code") if isinstance(payload, dict) else None)
    if not isinstance(payload, dict) or not all(payload.get(k) for k in _FIELDS):
        raise KeylessSessionError("AWS credentials response was incomplete")
    return {k: payload[k] for k in _FIELDS}
