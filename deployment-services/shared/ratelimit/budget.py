import logging
import socket
from functools import wraps

import redis
from django.conf import settings
from rest_framework.response import Response

from shared.errors.exception import HttpError

logger = logging.getLogger(__name__)

_pool = redis.ConnectionPool(
    host=settings.REDIS_HOST,
    port=settings.REDIS_PORT,
    password=settings.REDIS_PASSWORD,
    db=settings.REDIS_DB,
    decode_responses=True,
    max_connections=20,
    socket_timeout=5,
    socket_connect_timeout=5,
    socket_keepalive=True,
    socket_keepalive_options={
        socket.TCP_KEEPIDLE: 60,
        socket.TCP_KEEPINTVL: 10,
        socket.TCP_KEEPCNT: 5,
    },
    retry_on_timeout=True,
    health_check_interval=30,
)


def _redis():
    return redis.Redis(connection_pool=_pool)


def customer_call_budget(user_id, bucket: str, limit: int, window: int):
    key = f"budget:{bucket}:{user_id}"
    try:
        with _redis().pipeline() as pipe:
            pipe.incr(key)
            pipe.ttl(key)
            count, ttl = pipe.execute()
        if ttl == -1:
            _redis().expire(key, window)
            ttl = window
        if count > limit:
            return ttl
        return None
    except redis.RedisError as e:
        raise HttpError(message="Rate limiter unavailable", status_code=503) from e


def acquire_concurrency_slot(key: str, limit: int, ttl: int) -> bool:
    full_key = f"concurrency:{key}"
    try:
        count = _redis().incr(full_key)
        if count > limit:
            remaining = _redis().decr(full_key)
            if remaining <= 0:
                _redis().delete(full_key)
            return False
        _redis().expire(full_key, ttl)
        return True
    except redis.RedisError as e:
        raise HttpError(message="Rate limiter unavailable", status_code=503) from e


def release_concurrency_slot(key: str) -> None:
    full_key = f"concurrency:{key}"
    try:
        remaining = _redis().decr(full_key)
        if remaining <= 0:
            _redis().delete(full_key)
    except redis.RedisError as e:
        logger.warning(f"Could not release concurrency slot {full_key}: {e}")


def rate_limited(bucket: str, limit: int, window: int, methods: tuple[str, ...] | None = None):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if methods is not None and request.method not in methods:
                return view_func(request, *args, **kwargs)
            try:
                retry_after = customer_call_budget(request.user.id, bucket, limit, window)
            except HttpError as e:
                return Response({"error": e.message}, status=e.status_code)
            if retry_after is not None:
                return Response(
                    {"error": "Too many requests for this operation, try again later"},
                    status=429,
                    headers={"Retry-After": str(retry_after)},
                )
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
