import logging
import time
from collections.abc import Callable

logger = logging.getLogger(__name__)

TOKEN_EXPIRED = "token_expired"
ACCESS_REVOKED = "access_revoked"
AUTHORIZATION_UNAVAILABLE = "authorization_unavailable"


def token_expires_at(user) -> float | None:
    payload = getattr(user, "payload", None)
    exp = payload.get("exp") if isinstance(payload, dict) else None
    return float(exp) if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None


class StreamAuthorization:
    def __init__(
        self,
        recheck: Callable[[], object],
        *,
        expires_at: float | None,
        interval_seconds: float,
        clock: Callable[[], float] = time.time,
    ):
        self._recheck = recheck
        self._expires_at = expires_at
        self._interval = interval_seconds
        self._clock = clock
        self._next_check = clock() + interval_seconds

    def revoked_reason(self) -> str | None:
        now = self._clock()
        if self._expires_at is not None and now >= self._expires_at:
            return TOKEN_EXPIRED
        if now < self._next_check:
            return None
        self._next_check = now + self._interval
        try:
            self._recheck()
        except (LookupError, PermissionError):
            return ACCESS_REVOKED
        except Exception as exc:
            logger.warning("stream authorization re-check failed: %s", type(exc).__name__)
            return AUTHORIZATION_UNAVAILABLE
        return None
