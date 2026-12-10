import json

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-store",
    "X-Accel-Buffering": "no",
}
SSE_CONTENT_TYPE = "text/event-stream"

HEARTBEAT_INTERVAL_SECONDS = 15


def event(data: dict, *, event_type: str | None = None, frame_id: str | None = None) -> bytes:
    lines = []
    if frame_id is not None:
        lines.append(f"id: {frame_id}")
    if event_type is not None:
        lines.append(f"event: {event_type}")
    lines.append(f"data: {json.dumps(data, separators=(',', ':'))}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def heartbeat() -> bytes:
    return b": ping\n\n"
