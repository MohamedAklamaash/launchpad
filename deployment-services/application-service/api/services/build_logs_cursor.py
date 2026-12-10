from django.conf import settings
from django.core import signing

CURSOR_SALT = "build_logs_cursor"
MAX_CURSOR_AGE_SECONDS = 900
MAX_CURSOR_BYTES = 4096


class InvalidCursor(ValueError):
    pass


def encode_cursor(*, app_id: str, user_id: str, build_id: str, tokens: dict) -> str:
    payload = {
        "a": str(app_id),
        "u": str(user_id),
        "b": build_id,
        "t": tokens,
    }
    return signing.dumps(payload, key=settings.RUNTIME_LOGS_CURSOR_SECRET, salt=CURSOR_SALT)


def decode_cursor(cursor: str, *, app_id: str, user_id: str, build_id: str) -> dict:
    if not cursor or len(cursor.encode()) > MAX_CURSOR_BYTES:
        raise InvalidCursor("Invalid cursor")
    try:
        payload = signing.loads(
            cursor, key=settings.RUNTIME_LOGS_CURSOR_SECRET, salt=CURSOR_SALT,
            max_age=MAX_CURSOR_AGE_SECONDS, fallback_keys=[],
        )
    except signing.BadSignature as e:
        raise InvalidCursor("Invalid cursor") from e
    if (
        not isinstance(payload, dict)
        or payload.get("a") != str(app_id)
        or payload.get("u") != str(user_id)
        or payload.get("b") != build_id
        or not isinstance(payload.get("t"), dict)
    ):
        raise InvalidCursor("Invalid cursor")
    return payload
