import logging
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shared.crypto.github_token import GithubTokenCryptoError, open_token, seal

from api.models.source_credential import SourceCredential

logger = logging.getLogger(__name__)


def _aad(provider: str) -> bytes:
    return f"launchpad:source-token:v1:{provider}".encode()


def save(user, provider: str, base_url: str, secret: str, account_label: str) -> SourceCredential:
    sealed = seal(secret, settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(provider))
    credential, _ = SourceCredential.objects.update_or_create(
        user=user, provider=provider, base_url=base_url,
        defaults={
            "sealed_token": sealed, "account_label": account_label[:255], "token_kind": SourceCredential.PASTED,
            "sealed_refresh_token": "", "expires_at": None, "status": SourceCredential.ACTIVE,
        },
    )
    return credential


def save_oauth(user, provider: str, base_url: str, account_label: str, sealed_token: str,
               sealed_refresh_token: str | None, expires_at: datetime | None) -> SourceCredential | None:
    try:
        open_token(sealed_token, settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(provider))
        if sealed_refresh_token:
            open_token(sealed_refresh_token, settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(provider))
    except GithubTokenCryptoError as e:
        logger.error("Sign-in connection for %s on %s cannot be opened (%s); not stored", provider, base_url, e)
        return None
    credential, _ = SourceCredential.objects.update_or_create(
        user=user, provider=provider, base_url=base_url,
        defaults={
            "sealed_token": sealed_token, "account_label": account_label[:255], "token_kind": SourceCredential.OAUTH,
            "sealed_refresh_token": sealed_refresh_token or "", "expires_at": expires_at,
            "status": SourceCredential.ACTIVE,
        },
    )
    return credential


def find(user, provider: str, base_url: str) -> SourceCredential | None:
    return SourceCredential.objects.filter(user=user, provider=provider, base_url=base_url).first()


def pick(user, provider: str, base_url: str | None = None) -> SourceCredential | None:
    if base_url:
        return find(user, provider, base_url)
    return SourceCredential.objects.filter(user=user, provider=provider).order_by("created_at").first()


def for_user(user) -> list[SourceCredential]:
    return list(SourceCredential.objects.filter(user=user).order_by("provider", "base_url"))


def for_provider(user, provider: str) -> list[SourceCredential]:
    return list(SourceCredential.objects.filter(user=user, provider=provider).order_by("base_url"))


def delete(user, provider: str, base_url: str) -> bool:
    deleted, _ = SourceCredential.objects.filter(user=user, provider=provider, base_url=base_url).delete()
    return deleted > 0


REFRESH_MARGIN = timedelta(seconds=120)
REFRESH_TIMEOUT_SECONDS = 5


def _expiring(credential: SourceCredential) -> bool:
    return credential.expires_at is not None and credential.expires_at <= timezone.now() + REFRESH_MARGIN


def _call_refresh(provider: str, refresh_token: str):
    base = getattr(settings, "AUTH_SERVICE_URL", "").rstrip("/")
    try:
        response = requests.post(
            f"{base}/api/v1/user/oauth/{provider}/refresh", json={"refresh_token": refresh_token},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN}, timeout=REFRESH_TIMEOUT_SECONDS,
        )
    except requests.RequestException:
        return "unavailable", None
    if response.status_code == 200:
        try:
            return "ok", response.json()
        except ValueError:
            return "unavailable", None
    return ("rejected" if response.status_code == 400 else "unavailable"), None


def _apply_refresh(locked: SourceCredential, body: dict) -> bool:
    access, refresh = body.get("access_token"), body.get("refresh_token")
    if not isinstance(access, str) or not access:
        return False
    keys, aad = settings.GITHUB_TOKEN_ENCRYPTION_KEYS, _aad(locked.provider)
    locked.sealed_token = seal(access, keys, aad=aad)
    if isinstance(refresh, str) and refresh:
        locked.sealed_refresh_token = seal(refresh, keys, aad=aad)
    try:
        locked.expires_at = datetime.fromisoformat(str(body.get("expires_at")).replace("Z", "+00:00"))
    except ValueError:
        locked.expires_at = timezone.now() + timedelta(hours=1)
    locked.save(update_fields=["sealed_token", "sealed_refresh_token", "expires_at", "updated_at"])
    return True


def _open_refresh_token(credential: SourceCredential) -> str | None:
    if not credential.sealed_refresh_token:
        return None
    try:
        return open_token(credential.sealed_refresh_token, settings.GITHUB_TOKEN_ENCRYPTION_KEYS,
                          aad=_aad(credential.provider))[0]
    except GithubTokenCryptoError:
        return None


def _refresh(credential: SourceCredential) -> SourceCredential | None:
    with transaction.atomic():
        locked = SourceCredential.objects.select_for_update().get(pk=credential.pk)
        if locked.status != SourceCredential.ACTIVE:
            return None
        if not _expiring(locked):
            return locked
        refresh_token = _open_refresh_token(locked)
        outcome, body = _call_refresh(locked.provider, refresh_token) if refresh_token else ("rejected", None)
        if outcome == "ok" and _apply_refresh(locked, body):
            return locked
        if outcome in ("rejected", "ok"):
            locked.status = SourceCredential.NEEDS_RECONNECT
            locked.save(update_fields=["status", "updated_at"])
            logger.warning("%s connection %s needs the user to sign in again", locked.provider, locked.id)
            return None
        return locked if locked.expires_at and locked.expires_at > timezone.now() else None


def open_secret(credential: SourceCredential | None) -> str | None:
    if credential is None or credential.status != SourceCredential.ACTIVE:
        return None
    if credential.token_kind == SourceCredential.OAUTH and _expiring(credential):
        credential = _refresh(credential)
        if credential is None:
            return None
    try:
        secret, needs_reseal = open_token(
            credential.sealed_token, settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(credential.provider),
        )
    except GithubTokenCryptoError as e:
        logger.warning("Stored %s token %s cannot be opened (%s)", credential.provider, credential.id, e)
        return None
    if needs_reseal:
        credential.sealed_token = seal(secret, settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(credential.provider))
        credential.save(update_fields=["sealed_token", "updated_at"])
    return secret


def secret_for(user, provider: str, base_url: str) -> str | None:
    return open_secret(find(user, provider, base_url))
