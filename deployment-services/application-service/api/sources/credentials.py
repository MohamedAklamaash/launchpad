"""Pasted source tokens: sealed at rest with the GitHub token scheme and key list
(shared/crypto/github_token.py, GITHUB_TOKEN_ENCRYPTION_KEYS), a different AAD per provider so a
sealed value cannot be replayed as another provider's. Nothing here returns or logs a token except
`open_secret`, whose only callers build an Authorization header."""
import logging

from django.conf import settings
from shared.crypto.github_token import GithubTokenCryptoError, open_token, seal

from api.models.source_credential import SourceCredential

logger = logging.getLogger(__name__)


def _aad(provider: str) -> bytes:
    return f"launchpad:source-token:v1:{provider}".encode()


def save(user, provider: str, base_url: str, secret: str, account_label: str) -> SourceCredential:
    sealed = seal(secret, settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(provider))
    credential, _ = SourceCredential.objects.update_or_create(
        user=user, provider=provider, base_url=base_url,
        defaults={"sealed_token": sealed, "account_label": account_label[:255]},
    )
    return credential


def find(user, provider: str, base_url: str) -> SourceCredential | None:
    return SourceCredential.objects.filter(user=user, provider=provider, base_url=base_url).first()


def pick(user, provider: str, base_url: str | None = None) -> SourceCredential | None:
    """The credential to browse with: the named host's, else the user's first for the provider."""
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


def open_secret(credential: SourceCredential | None) -> str | None:
    """The unsealed token, or None when there is no credential or it cannot be opened."""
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
