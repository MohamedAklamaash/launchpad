"""Platform kill switch: pauses every new provisioning run and deploy, platform-wide, without
touching anything already running in customer accounts. Teardown, cleanup and reads stay allowed:
deleting saves money.

On when either is set:
- env `LAUNCHPAD_KILL_SWITCH=1` (read at each check; the operator's hard stop), or
- the Redis key `launchpad:kill_switch` (set through the admin API, shared by infrastructure- and
  application-service, which use the same Redis database).
If Redis is unreachable the switch reads as off: an outage must not silently stop the platform,
and the env switch still works.
"""
import json
import logging
import os
import time

from shared.errors.exception import HttpError

logger = logging.getLogger(__name__)

REDIS_KEY = "launchpad:kill_switch"
ENV_VAR = "LAUNCHPAD_KILL_SWITCH"
CODE = "platform_paused"
_TRUE = ("1", "true", "yes", "on")


class PlatformPaused(HttpError):
    code = CODE

    def __init__(self, reason: str = ""):
        self.reason = reason
        super().__init__(
            message="Launchpad has paused new provisioning and deploys"
            + (f": {reason}" if reason else "")
            + ". Running apps are unaffected and deleting still works.",
            status_code=503,
        )

    def as_response_body(self) -> dict:
        return {"error": self.message, "code": self.code, "reason": self.reason}


def _redis():
    from shared.ratelimit.budget import _redis as client

    return client()


def state() -> dict:
    if os.environ.get(ENV_VAR, "").strip().lower() in _TRUE:
        return {"paused": True, "source": "env", "reason": os.environ.get(f"{ENV_VAR}_REASON", ""), "by": "", "at": None}
    try:
        raw = _redis().get(REDIS_KEY)
    except Exception:
        logger.warning("kill switch: Redis unreachable; treating as off", exc_info=True)
        return {"paused": False, "source": "unavailable", "reason": "", "by": "", "at": None}
    if not raw:
        return {"paused": False, "source": "", "reason": "", "by": "", "at": None}
    data = json.loads(raw)
    return {"paused": True, "source": "admin", "reason": data.get("reason", ""), "by": data.get("by", ""), "at": data.get("at")}


def is_paused() -> bool:
    return state()["paused"]


def require_running() -> None:
    current = state()
    if current["paused"]:
        raise PlatformPaused(current["reason"])


def pause(reason: str, by: str) -> dict:
    _redis().set(REDIS_KEY, json.dumps({"reason": reason, "by": by, "at": time.time()}))
    logger.warning("kill switch ON by %s: %s", by, reason)
    return state()


def resume(by: str) -> dict:
    _redis().delete(REDIS_KEY)
    logger.warning("kill switch OFF by %s", by)
    return state()
