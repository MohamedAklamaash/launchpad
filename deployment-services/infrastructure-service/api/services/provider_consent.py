"""Single-use consent state for providers whose trust starts with an admin-consent redirect.

The state sent through the provider's consent page is "<infra id>.<nonce>". Only the nonce's
SHA-256 is stored; the redirect proves possession of it, like the onboarding token, so a tenant
admin who has no Launchpad account can complete consent. Binding the tenant burns the nonce.
"""
import hashlib
import secrets
import uuid
from datetime import datetime

from django.db import transaction
from django.utils import timezone

GRANTED = "granted"
DENIED = "denied"
INVALID = "invalid"
EXPIRED = "expired"
TENANT_MISMATCH = "tenant_mismatch"


def _hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()


def consent_record(infra) -> dict:
    return dict(infra.provider_consent) if isinstance(infra.provider_consent, dict) else {}


def issue_state(infra, trust_mode) -> str:
    from api.models.infrastructure import ONBOARDING_TOKEN_TTL

    nonce = secrets.token_urlsafe(32)
    record = consent_record(infra)
    record.update({
        "trust_mode": trust_mode,
        "nonce_hash": _hash(nonce),
        "expires_at": (timezone.now() + ONBOARDING_TOKEN_TTL).isoformat(),
    })
    infra.provider_consent = record
    infra.save(update_fields=["provider_consent"])
    return f"{infra.id}.{nonce}"


def parse_state(state):
    infra_id, _, nonce = str(state or "").partition(".")
    try:
        infra_id = str(uuid.UUID(infra_id))
    except ValueError:
        return None, None
    return (infra_id, nonce) if nonce else (None, None)


def bind_tenant(infra_id, nonce, tenant_id, *, required_tenant=None) -> str:
    """Burns the nonce and records the consenting tenant. required_tenant pins an already-onboarded
    infrastructure to the tenant it was connected from."""
    from api.models.infrastructure import Infrastructure

    with transaction.atomic():
        infra = Infrastructure.objects.select_for_update().filter(id=infra_id).first()
        record = consent_record(infra) if infra is not None else {}
        stored = record.get("nonce_hash")
        if not stored or not secrets.compare_digest(stored, _hash(nonce)):
            return INVALID
        record.pop("nonce_hash", None)
        expires_at = record.pop("expires_at", None)
        outcome = GRANTED
        if expires_at and timezone.now() > datetime.fromisoformat(expires_at):
            outcome = EXPIRED
        elif required_tenant and required_tenant != tenant_id:
            outcome = TENANT_MISMATCH
        else:
            record["tenant_id"] = tenant_id
            record["consented_at"] = timezone.now().isoformat()
        infra.provider_consent = record
        infra.save(update_fields=["provider_consent"])
        return outcome


def bound_tenant(infra):
    return consent_record(infra).get("tenant_id")
