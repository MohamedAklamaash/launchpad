from dataclasses import dataclass

import redis

from shared.errors.exception import HttpError
from shared.ratelimit.budget import _redis

WINDOW_SECONDS = 3600

SCOPE_PHRASES = {
    "user": "for your account",
    "org": "for this organization",
    "app": "for this application",
}


@dataclass(frozen=True)
class QuotaRule:
    action: str
    scope: str
    limit: int
    noun: str


class QuotaExceeded(Exception):
    code = "quota_exceeded"

    def __init__(self, rule: QuotaRule, retry_after: int):
        self.rule = rule
        self.retry_after = max(1, int(retry_after))
        minutes = max(1, -(-self.retry_after // 60))
        super().__init__(
            f"{rule.action.capitalize()} quota reached: {rule.limit} {rule.noun} per hour "
            f"{SCOPE_PHRASES[rule.scope]}. Try again in {minutes} minute{'s' if minutes != 1 else ''}."
        )

    def as_response_body(self) -> dict:
        return {
            "error": str(self),
            "code": self.code,
            "scope": self.rule.scope,
            "action": self.rule.action,
            "limit": self.rule.limit,
            "retry_after": self.retry_after,
        }


def _key(rule: QuotaRule, subject) -> str:
    return f"quota:{rule.action}:{rule.scope}:{subject}"


def _consume(client, key: str, limit: int) -> int | None:
    with client.pipeline() as pipe:
        pipe.incr(key)
        pipe.ttl(key)
        count, ttl = pipe.execute()
    if ttl is None or ttl < 0:
        client.expire(key, WINDOW_SECONDS)
        ttl = WINDOW_SECONDS
    return ttl if count > limit else None


def charge(rules, subjects: dict) -> None:
    charged = []
    try:
        client = _redis()
        for rule in rules:
            subject = subjects.get(rule.scope)
            if subject is None or rule.limit <= 0:
                continue
            key = _key(rule, subject)
            retry_after = _consume(client, key, rule.limit)
            charged.append(key)
            if retry_after is not None:
                for done in charged:
                    client.decr(done)
                raise QuotaExceeded(rule, retry_after)
    except redis.RedisError as e:
        raise HttpError(message="Rate limiter unavailable", status_code=503) from e
