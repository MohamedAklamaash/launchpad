import base64
import hashlib
import logging

from cryptography.fernet import Fernet

logger = logging.getLogger(__name__)


def _derive_dev_fallback_key() -> str:
    digest = hashlib.sha256(b"launchpad-dev-only-envs-key").digest()
    return base64.urlsafe_b64encode(digest).decode("ascii")


DEV_FALLBACK_KEY = _derive_dev_fallback_key()

_KNOWN_WEAK_KEYS = frozenset({DEV_FALLBACK_KEY})


def load_keys(raw: str, is_dev: bool) -> tuple[str, ...]:
    keys = tuple(k.strip() for k in (raw or "").split(",") if k.strip())
    if not keys:
        if is_dev:
            logger.warning(
                "APP_ENVS_ENCRYPTION_KEYS not set — using the fixed MODE=dev key. "
                "Application.envs is NOT confidential in this environment."
            )
            return (DEV_FALLBACK_KEY,)
        raise ValueError(
            "APP_ENVS_ENCRYPTION_KEYS must be set outside MODE=dev — it encrypts "
            "Application.envs at rest and has no safe default."
        )
    for key in keys:
        try:
            Fernet(key)
        except Exception as exc:
            raise ValueError(f"APP_ENVS_ENCRYPTION_KEYS contains an invalid Fernet key: {exc}") from exc
    if not is_dev and _KNOWN_WEAK_KEYS.intersection(keys):
        raise ValueError(
            "APP_ENVS_ENCRYPTION_KEYS outside MODE=dev must not include the derived "
            "MODE=dev fallback key — generate a real key (see env.example)."
        )
    return keys
