import logging
import socket

import redis
from django.conf import settings

from shared.enums.org_role import OrgRole

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 60

_NONE_SENTINEL = "__none__"

_pool = redis.ConnectionPool(
    host=settings.REDIS_HOST,
    port=settings.REDIS_PORT,
    password=settings.REDIS_PASSWORD,
    db=settings.REDIS_DB,
    decode_responses=True,
    max_connections=20,
    socket_timeout=0.5,
    socket_connect_timeout=0.5,
    socket_keepalive=True,
    socket_keepalive_options={
        socket.TCP_KEEPIDLE: 60,
        socket.TCP_KEEPINTVL: 10,
        socket.TCP_KEEPCNT: 5,
    },
    retry_on_timeout=False,
    health_check_interval=30,
)


def _redis():
    return redis.Redis(connection_pool=_pool)


def _cache_key(org_id, account_id) -> str:
    service_name = getattr(settings, "SERVICE_NAME", "unknown-service")
    return f"org_role:{service_name}:{org_id}:{account_id}"


def get_cached_role(org_id, account_id):
    try:
        value = _redis().get(_cache_key(org_id, account_id))
    except redis.RedisError:
        logger.warning("org_role cache read failed — falling back to the database", exc_info=True)
        return False, None
    if value is None:
        return False, None
    if value == _NONE_SENTINEL:
        return True, None
    if value not in OrgRole.values:
        logger.warning("org_role cache returned an unrecognized value — treating as a miss")
        return False, None
    return True, value


def set_cached_role(org_id, account_id, role) -> None:
    try:
        _redis().set(_cache_key(org_id, account_id), role or _NONE_SENTINEL, ex=CACHE_TTL_SECONDS)
    except redis.RedisError:
        logger.warning("org_role cache write failed", exc_info=True)


def evict_cached_role(org_id, account_id) -> None:
    if not org_id or not account_id:
        return
    try:
        _redis().delete(_cache_key(org_id, account_id))
    except redis.RedisError:
        logger.warning("org_role cache eviction failed", exc_info=True)
