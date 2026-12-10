from django.conf import settings
from django.core import signing

CURSOR_SALT = "runtime_logs_stream_cursor"
MAX_CURSOR_AGE_SECONDS = 900
MAX_CURSOR_BYTES = 4096
MAX_WATERMARK_IDS = 200


class InvalidCursor(ValueError):
    pass


def encode_watermark(*, app_id, user_id, container: str, ts_ms: int, ids: list) -> str:
    payload = {
        "a": str(app_id),
        "u": str(user_id),
        "c": container,
        "ts": ts_ms,
        "ids": list(ids)[-MAX_WATERMARK_IDS:],
    }
    return signing.dumps(payload, key=settings.RUNTIME_LOGS_CURSOR_SECRET, salt=CURSOR_SALT)


def decode_watermark(cursor: str, *, app_id, user_id, container: str) -> dict:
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
        or payload.get("c") != container
        or not isinstance(payload.get("ts"), int)
        or not isinstance(payload.get("ids"), list)
    ):
        raise InvalidCursor("Invalid cursor")
    return payload
