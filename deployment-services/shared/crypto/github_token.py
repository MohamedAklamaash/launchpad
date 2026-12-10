"""At-rest encryption for the GitHub OAuth token carried in User.metadata['github']['token'].

auth-service seals the token (identity-services/services/auth-service/src/utils/
github-token-crypto.ts) and the `auth.user.registered` event carries the sealed value into
every user mirror. Only application-service decrypts, to call GitHub for builds. Wire
format, byte for byte the same as the TypeScript side:

    enc:v1:<kid>:<base64url(nonce[12] | ciphertext | tag[16])>

AES-256-GCM, random 96-bit nonce, fixed AAD; kid = first 8 hex chars of sha256(key).
GITHUB_TOKEN_ENCRYPTION_KEYS is a comma list of base64 32-byte keys: the first encrypts,
all decrypt. A value without the `enc:` prefix is a legacy plaintext row.
"""
import base64
import binascii
import hashlib
import logging
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

SEALED_PREFIX = "enc:v1:"
_AAD = b"launchpad:github-token:v1"
_NONCE_BYTES = 12
_TAG_BYTES = 16
_KEY_BYTES = 32

# Derived from a public constant, so no key-shaped literal is committed. Anyone can
# recompute it: used only in MODE=dev and refused everywhere else.
DEV_FALLBACK_KEY = hashlib.sha256(b"launchpad-dev-only-github-token-key").digest()


class GithubTokenCryptoError(Exception):
    pass


@dataclass(frozen=True)
class GithubTokenKey:
    id: str
    key: bytes


def _key(raw: bytes) -> GithubTokenKey:
    return GithubTokenKey(id=hashlib.sha256(raw).hexdigest()[:8], key=raw)


def _decode_key(entry: str) -> bytes:
    normalized = entry.replace("-", "+").replace("_", "/")
    try:
        raw = base64.b64decode(normalized, validate=True)
    except (binascii.Error, ValueError):
        raise GithubTokenCryptoError("GITHUB_TOKEN_ENCRYPTION_KEYS entry is not base64") from None
    if len(raw) != _KEY_BYTES:
        raise GithubTokenCryptoError(f"GITHUB_TOKEN_ENCRYPTION_KEYS entry must decode to {_KEY_BYTES} bytes")
    return raw


def load_keys(raw: str, is_dev: bool) -> tuple[GithubTokenKey, ...]:
    """Required outside MODE=dev; the dev fallback is refused there even if configured."""
    entries = [e.strip() for e in (raw or "").split(",") if e.strip()]
    if not entries:
        if is_dev:
            logger.warning("GITHUB_TOKEN_ENCRYPTION_KEYS not set: using the fixed MODE=dev key")
            return (_key(DEV_FALLBACK_KEY),)
        raise GithubTokenCryptoError("GITHUB_TOKEN_ENCRYPTION_KEYS must be set outside MODE=dev")
    keys = tuple(_key(_decode_key(e)) for e in entries)
    if not is_dev and any(k.key == DEV_FALLBACK_KEY for k in keys):
        raise GithubTokenCryptoError("GITHUB_TOKEN_ENCRYPTION_KEYS must not include the development fallback key")
    return keys


def is_sealed(value) -> bool:
    return isinstance(value, str) and value.startswith("enc:")


def seal(plaintext: str, keys, nonce: bytes | None = None) -> str:
    if not keys:
        raise GithubTokenCryptoError("no GitHub token encryption key configured")
    primary = keys[0]
    nonce = nonce if nonce is not None else os.urandom(_NONCE_BYTES)
    blob = nonce + AESGCM(primary.key).encrypt(nonce, plaintext.encode("utf-8"), _AAD)
    payload = base64.urlsafe_b64encode(blob).rstrip(b"=").decode("ascii")
    return f"{SEALED_PREFIX}{primary.id}:{payload}"


def open_token(value: str, keys) -> tuple[str, bool]:
    """(token, needs_reseal). needs_reseal is True for legacy plaintext and for a value
    sealed under a key other than the primary one."""
    if not is_sealed(value):
        return value, True
    if not value.startswith(SEALED_PREFIX):
        raise GithubTokenCryptoError("unsupported GitHub token encryption version")
    parts = value[len(SEALED_PREFIX):].split(":")
    if len(parts) != 2 or not all(parts):
        raise GithubTokenCryptoError("malformed sealed GitHub token")
    kid, payload = parts
    match = next((k for k in keys if k.id == kid), None)
    if match is None:
        raise GithubTokenCryptoError("no configured key matches the sealed GitHub token")
    try:
        blob = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    except (binascii.Error, ValueError):
        raise GithubTokenCryptoError("malformed sealed GitHub token") from None
    if len(blob) < _NONCE_BYTES + _TAG_BYTES:
        raise GithubTokenCryptoError("malformed sealed GitHub token")
    try:
        plaintext = AESGCM(match.key).decrypt(blob[:_NONCE_BYTES], blob[_NONCE_BYTES:], _AAD)
    except InvalidTag:
        raise GithubTokenCryptoError("sealed GitHub token failed authentication") from None
    return plaintext.decode("utf-8"), match is not keys[0]
