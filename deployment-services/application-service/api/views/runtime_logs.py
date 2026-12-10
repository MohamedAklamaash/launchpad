import logging
import time
import uuid

from django.conf import settings
from django.http import HttpRequest, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import api_view, renderer_classes
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from shared.errors.exception import HttpError
from shared.ratelimit.budget import (
    acquire_concurrency_slot,
    customer_call_budget,
    release_concurrency_slot,
)
from shared.sse.authorization import StreamAuthorization, token_expires_at
from shared.sse.framing import SSE_CONTENT_TYPE, SSE_HEADERS
from shared.sse.framing import event as sse_event
from shared.sse.process_slots import STREAM_SLOTS, SlotReleasingStream
from shared.sse.renderers import EventStreamErrorRenderer

from api.services.owner_only import get_owner_authorized_app
from api.services.runtime_logs_audit import record_access
from api.services.runtime_logs_cursor import InvalidCursor
from api.services.runtime_logs_service import (
    CONTAINERS,
    NotDeployedError,
    RuntimeLogsService,
    UpstreamError,
    UpstreamUnavailableError,
)
from api.services.runtime_logs_stream_cursor import (
    InvalidCursor as InvalidWatermark,
)
from api.services.runtime_logs_stream_cursor import (
    decode_watermark,
    encode_watermark,
)

logger = logging.getLogger(__name__)

runtime_logs_service = RuntimeLogsService()

RATE_LIMIT_BUCKET = "runtime_logs"
STREAM_CONCURRENCY_KEY_PREFIX = "log_streams"
STREAM_CONCURRENCY_TTL_MARGIN_SECONDS = 30
GLOBAL_STREAM_KEY = f"{STREAM_CONCURRENCY_KEY_PREFIX}:global"

def _acquire_global_stream_slot() -> bool:
    limit = settings.LOG_STREAM_MAX_GLOBAL
    if limit <= 0:
        return True
    ttl = settings.LOG_STREAM_MAX_DURATION_SECONDS + STREAM_CONCURRENCY_TTL_MARGIN_SECONDS
    try:
        return acquire_concurrency_slot(GLOBAL_STREAM_KEY, limit=limit, ttl=ttl)
    except HttpError:
        return False


def _release_stream_slots() -> None:
    STREAM_SLOTS.release()
    if settings.LOG_STREAM_MAX_GLOBAL > 0:
        release_concurrency_slot(GLOBAL_STREAM_KEY)



class RuntimeLogsQuerySerializer(serializers.Serializer):
    container = serializers.ChoiceField(choices=list(CONTAINERS), required=False, default="app")
    minutes = serializers.IntegerField(required=False, min_value=1, max_value=60)
    cursor = serializers.CharField(required=False, allow_blank=False, max_length=4096)
    previous = serializers.BooleanField(required=False, default=False)


class RuntimeLogEventSerializer(serializers.Serializer):
    timestamp = serializers.CharField()
    message = serializers.CharField()


class RuntimeLogsResponseSerializer(serializers.Serializer):
    events = RuntimeLogEventSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)
    truncated = serializers.BooleanField()


class RuntimeLogsErrorSerializer(serializers.Serializer):
    error = serializers.CharField()


class RuntimeLogsStreamQuerySerializer(serializers.Serializer):
    container = serializers.ChoiceField(choices=list(CONTAINERS), required=False, default="app")


def _client_ip(request: HttpRequest) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "") or ""


def _no_store(response: Response, request_id: str) -> Response:
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Request-Id"] = request_id
    return response


@extend_schema(
    summary="Tail an application's runtime logs",
    description=(
        "Owner only. Reads on demand from the customer's own CloudWatch Logs (ECS) or "
        "cluster (EKS) via the assumed deployment role — nothing is stored on the platform. "
        "Bounded window (max 60 minutes), bounded page size, budgeted per user."
    ),
    parameters=[
        OpenApiParameter("app_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        OpenApiParameter("container", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("minutes", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("cursor", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("previous", OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False),
    ],
    responses={
        200: RuntimeLogsResponseSerializer,
        400: RuntimeLogsErrorSerializer,
        403: RuntimeLogsErrorSerializer,
        404: RuntimeLogsErrorSerializer,
        409: RuntimeLogsErrorSerializer,
        429: RuntimeLogsErrorSerializer,
        502: RuntimeLogsErrorSerializer,
        503: RuntimeLogsErrorSerializer,
    },
    methods=["GET"],
)
@csrf_exempt
@api_view(["GET"])
def runtime_logs(request: HttpRequest, app_id):
    request_id = str(uuid.uuid4())
    client_ip = _client_ip(request)
    started = time.monotonic()

    def _respond(response_status, body, *, headers=None, container=None, infra_id=None,
                 compute_type=None, window_start_ms=None, window_end_ms=None, cursor_present=False,
                 aws_error_code=None, event_count=0, total_bytes=0):
        record_access(
            request_id=request_id, user_id=request.user.id, app_id=app_id, infra_id=infra_id,
            compute_type=compute_type, container=container, window_start_ms=window_start_ms,
            window_end_ms=window_end_ms, cursor_present=cursor_present, status_code=response_status,
            aws_error_code=aws_error_code, event_count=event_count, total_bytes=total_bytes,
            duration_ms=int((time.monotonic() - started) * 1000), client_ip=client_ip,
        )
        return _no_store(Response(body, status=response_status, headers=headers), request_id)

    try:
        retry_after = customer_call_budget(
            request.user.id, RATE_LIMIT_BUCKET,
            limit=settings.RATE_BUDGET_RUNTIME_LOGS_LIMIT,
            window=settings.RATE_BUDGET_RUNTIME_LOGS_WINDOW_SECONDS,
        )
    except HttpError as e:
        return _respond(e.status_code, {"error": e.message})
    if retry_after is not None:
        return _respond(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"error": "Too many requests for this operation, try again later"},
            headers={"Retry-After": str(retry_after)},
        )

    allowed_params = set(RuntimeLogsQuerySerializer().fields)
    unknown = set(request.query_params) - allowed_params
    if unknown:
        return _respond(status.HTTP_400_BAD_REQUEST, {"error": "Unknown query parameter"})

    query = RuntimeLogsQuerySerializer(data=request.query_params)
    if not query.is_valid():
        return _respond(status.HTTP_400_BAD_REQUEST, {"error": "Invalid query parameters"})
    params = query.validated_data
    container = params.get("container", "app")
    cursor = params.get("cursor")

    try:
        result = runtime_logs_service.get_logs(
            user_id=request.user.id, app_id=app_id, container=container,
            minutes=params.get("minutes"), cursor=cursor, previous=params.get("previous", False),
            actor=request.user,
        )
    except LookupError:
        return _respond(status.HTTP_404_NOT_FOUND, {"error": "Application not found"},
                         container=container, cursor_present=bool(cursor))
    except PermissionError:
        return _respond(status.HTTP_403_FORBIDDEN, {"error": "Forbidden"},
                         container=container, cursor_present=bool(cursor))
    except (ValueError, InvalidCursor):
        return _respond(status.HTTP_400_BAD_REQUEST, {"error": "Invalid request"},
                         container=container, cursor_present=bool(cursor))
    except NotDeployedError:
        return _respond(status.HTTP_409_CONFLICT, {"error": "Application is not deployed"},
                         container=container, cursor_present=bool(cursor))
    except UpstreamUnavailableError:
        return _respond(status.HTTP_503_SERVICE_UNAVAILABLE, {"error": "Service temporarily unavailable"},
                         container=container, cursor_present=bool(cursor))
    except UpstreamError as e:
        logger.warning("runtime_logs upstream error", extra={"request_id": request_id, "aws_error_code": e.code})
        return _respond(
            status.HTTP_502_BAD_GATEWAY, {"error": "Upstream call failed", "code": e.code},
            container=container, cursor_present=bool(cursor), aws_error_code=e.code,
        )
    except Exception as e:
        logger.error("Unhandled runtime logs error: %s", type(e).__name__, extra={"request_id": request_id})
        return _respond(status.HTTP_500_INTERNAL_SERVER_ERROR, {"error": "Internal error"},
                         container=container, cursor_present=bool(cursor))

    return _respond(
        status.HTTP_200_OK,
        {"events": result.events, "next_cursor": result.next_cursor, "truncated": result.truncated},
        container=result.container, infra_id=result.infra_id, compute_type=result.compute_type,
        window_start_ms=result.window_start_ms, window_end_ms=result.window_end_ms,
        cursor_present=bool(cursor), event_count=result.event_count, total_bytes=result.total_bytes,
    )


def _stream_generator(ctx, *, authorization, container, app_id, user_id, request_id, slot_key, request_started, watermark):
    tick_seconds = settings.LOG_STREAM_TICK_SECONDS
    heartbeat_seconds = settings.LOG_STREAM_HEARTBEAT_SECONDS
    max_duration = settings.LOG_STREAM_MAX_DURATION_SECONDS
    stream_started = time.monotonic()
    last_frame_at = stream_started - heartbeat_seconds
    event_count = 0
    total_bytes = 0
    try:
        while True:
            if time.monotonic() - stream_started > max_duration:
                yield sse_event({"reason": "max_duration"}, event_type="end")
                return
            revoked = authorization.revoked_reason()
            if revoked:
                yield sse_event({"reason": revoked}, event_type="end")
                return

            try:
                events, watermark = runtime_logs_service.tail_stream(ctx, watermark)
            except UpstreamError as e:
                logger.warning(
                    "runtime_logs stream upstream error",
                    extra={"request_id": request_id, "aws_error_code": e.code},
                )
                yield sse_event({"error": "Upstream call failed", "code": e.code}, event_type="error")
                yield sse_event({"reason": "upstream_error"}, event_type="end")
                return
            except Exception as e:
                logger.error(
                    "Unhandled runtime logs stream error: %s", type(e).__name__,
                    extra={"request_id": request_id},
                )
                yield sse_event({"error": "Internal error"}, event_type="error")
                yield sse_event({"reason": "internal_error"}, event_type="end")
                return

            frame_id = encode_watermark(
                app_id=app_id, user_id=user_id, container=container,
                ts_ms=watermark["ts"], ids=watermark["ids"],
            )
            if events:
                event_count += len(events)
                total_bytes += sum(len(e.get("message", "").encode("utf-8", "replace")) for e in events)
                yield sse_event({"events": events}, event_type="message", frame_id=frame_id)
                last_frame_at = time.monotonic()

            now = time.monotonic()
            if now - last_frame_at >= heartbeat_seconds:
                yield sse_event({}, event_type="heartbeat", frame_id=frame_id)
                last_frame_at = now
            time.sleep(tick_seconds)
    finally:
        ctx.close()
        release_concurrency_slot(slot_key)
        logger.info(
            "runtime_logs stream closed",
            extra={
                "request_id": request_id, "event_count": event_count, "bytes": total_bytes,
                "duration_ms": int((time.monotonic() - request_started) * 1000),
            },
        )


@extend_schema(
    summary="Stream an application's runtime logs over SSE",
    description=(
        "Owner only. Same authorization, redaction, and no-store posture as GET .../logs, "
        "but a long-lived `text/event-stream` connection instead of a polled JSON "
        "response. The per-user rate budget and concurrent-stream cap are both charged "
        "once, on open; every subsequent tick is free. Resumable via `Last-Event-ID`. "
        "Ends with `event: end` after a hard 10-minute duration or an upstream error; "
        "the client is expected to reconnect with backoff."
    ),
    parameters=[
        OpenApiParameter("app_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
        OpenApiParameter("container", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
    ],
    responses={
        400: RuntimeLogsErrorSerializer,
        403: RuntimeLogsErrorSerializer,
        404: RuntimeLogsErrorSerializer,
        409: RuntimeLogsErrorSerializer,
        429: RuntimeLogsErrorSerializer,
        502: RuntimeLogsErrorSerializer,
        503: RuntimeLogsErrorSerializer,
    },
    methods=["GET"],
)
@csrf_exempt
@api_view(["GET"])
@renderer_classes([JSONRenderer, EventStreamErrorRenderer])
def runtime_logs_stream(request: HttpRequest, app_id):
    request_id = str(uuid.uuid4())
    client_ip = _client_ip(request)
    started = time.monotonic()
    user_id = request.user.id

    def _error(response_status, body, *, headers=None, container=None):
        record_access(
            request_id=request_id, user_id=user_id, app_id=app_id, container=container,
            status_code=response_status, duration_ms=int((time.monotonic() - started) * 1000),
            client_ip=client_ip,
        )
        return _no_store(Response(body, status=response_status, headers=headers), request_id)

    try:
        retry_after = customer_call_budget(
            user_id, RATE_LIMIT_BUCKET,
            limit=settings.RATE_BUDGET_RUNTIME_LOGS_LIMIT,
            window=settings.RATE_BUDGET_RUNTIME_LOGS_WINDOW_SECONDS,
        )
    except HttpError as e:
        return _error(e.status_code, {"error": e.message})
    if retry_after is not None:
        return _error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"error": "Too many requests for this operation, try again later"},
            headers={"Retry-After": str(retry_after)},
        )

    allowed_params = set(RuntimeLogsStreamQuerySerializer().fields)
    unknown = set(request.query_params) - allowed_params
    if unknown:
        return _error(status.HTTP_400_BAD_REQUEST, {"error": "Unknown query parameter"})

    query = RuntimeLogsStreamQuerySerializer(data=request.query_params)
    if not query.is_valid():
        return _error(status.HTTP_400_BAD_REQUEST, {"error": "Invalid query parameters"})
    container = query.validated_data.get("container", "app")

    slot_key = f"{STREAM_CONCURRENCY_KEY_PREFIX}:{user_id}"
    slot_ttl = settings.LOG_STREAM_MAX_DURATION_SECONDS + STREAM_CONCURRENCY_TTL_MARGIN_SECONDS
    try:
        acquired = acquire_concurrency_slot(
            slot_key, limit=settings.LOG_STREAM_MAX_CONCURRENT_PER_USER, ttl=slot_ttl,
        )
    except HttpError as e:
        return _error(e.status_code, {"error": e.message}, container=container)
    if not acquired:
        return _error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"error": "Too many concurrent log streams open for this user"},
            container=container,
        )

    try:
        ctx = runtime_logs_service.open_stream(
            user_id=user_id, app_id=app_id, container=container, actor=request.user,
        )
    except LookupError:
        release_concurrency_slot(slot_key)
        return _error(status.HTTP_404_NOT_FOUND, {"error": "Application not found"}, container=container)
    except PermissionError:
        release_concurrency_slot(slot_key)
        return _error(status.HTTP_403_FORBIDDEN, {"error": "Forbidden"}, container=container)
    except ValueError:
        release_concurrency_slot(slot_key)
        return _error(status.HTTP_400_BAD_REQUEST, {"error": "Invalid request"}, container=container)
    except NotDeployedError:
        release_concurrency_slot(slot_key)
        return _error(status.HTTP_409_CONFLICT, {"error": "Application is not deployed"}, container=container)
    except UpstreamUnavailableError:
        release_concurrency_slot(slot_key)
        return _error(
            status.HTTP_503_SERVICE_UNAVAILABLE, {"error": "Service temporarily unavailable"},
            container=container,
        )
    except UpstreamError as e:
        release_concurrency_slot(slot_key)
        logger.warning(
            "runtime_logs stream open upstream error",
            extra={"request_id": request_id, "aws_error_code": e.code},
        )
        return _error(
            status.HTTP_502_BAD_GATEWAY, {"error": "Upstream call failed", "code": e.code},
            container=container,
        )
    except Exception as e:
        release_concurrency_slot(slot_key)
        logger.error(
            "Unhandled runtime logs stream open error: %s", type(e).__name__,
            extra={"request_id": request_id},
        )
        return _error(status.HTTP_500_INTERNAL_SERVER_ERROR, {"error": "Internal error"}, container=container)

    watermark = None
    last_event_id = request.headers.get("Last-Event-ID")
    if last_event_id:
        try:
            watermark = decode_watermark(last_event_id, app_id=app_id, user_id=user_id, container=container)
        except InvalidWatermark:
            watermark = None

    if not STREAM_SLOTS.try_acquire(settings.LOG_STREAM_MAX_PER_PROCESS):
        ctx.close()
        release_concurrency_slot(slot_key)
        logger.warning("log stream refused: this worker holds its maximum of open streams",
                       extra={"request_id": request_id})
        return _error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"error": "Too many open log streams on this server, retry shortly"},
            headers={"Retry-After": "5"}, container=container,
        )

    if not _acquire_global_stream_slot():
        STREAM_SLOTS.release()
        ctx.close()
        release_concurrency_slot(slot_key)
        logger.warning("log stream refused: the platform-wide stream cap is reached",
                       extra={"request_id": request_id})
        return _error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"error": "Too many open log streams on this server, retry shortly"},
            headers={"Retry-After": "5"}, container=container,
        )

    authorization = StreamAuthorization(
        lambda: get_owner_authorized_app(user_id, app_id, request.user),
        expires_at=token_expires_at(request.user),
        interval_seconds=settings.LOG_STREAM_AUTHZ_RECHECK_SECONDS,
    )

    record_access(
        request_id=request_id, user_id=user_id, app_id=app_id, infra_id=ctx.infra.id,
        compute_type=ctx.compute_type, container=container, status_code=status.HTTP_200_OK,
        duration_ms=int((time.monotonic() - started) * 1000), client_ip=client_ip,
    )

    response = StreamingHttpResponse(
        SlotReleasingStream(_stream_generator(
            ctx, authorization=authorization, container=container, app_id=app_id, user_id=user_id, request_id=request_id,
            slot_key=slot_key, request_started=started, watermark=watermark,
        ), _release_stream_slots),
        content_type=SSE_CONTENT_TYPE,
    )
    response["X-Request-Id"] = request_id
    for header, value in SSE_HEADERS.items():
        response[header] = value
    return response
