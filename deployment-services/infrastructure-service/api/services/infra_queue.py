import json
import logging
import os
import socket
from datetime import timedelta

import redis
from django.conf import settings
from django.db import models
from django.utils import timezone
from shared.observability.request_context import stamp_job

logger = logging.getLogger(__name__)

DB_LOCK_STALENESS_SECONDS = int(os.environ.get("INFRA_DB_LOCK_STALENESS_SECONDS", "900"))

_BLPOP_TIMEOUT = 5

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

_blocking_pool = redis.ConnectionPool(
    host=settings.REDIS_HOST,
    port=settings.REDIS_PORT,
    password=settings.REDIS_PASSWORD,
    db=settings.REDIS_DB,
    decode_responses=True,
    max_connections=5,
    socket_timeout=_BLPOP_TIMEOUT + 5,
    socket_connect_timeout=5,
    socket_keepalive=True,
    socket_keepalive_options={
        socket.TCP_KEEPIDLE: 60,
        socket.TCP_KEEPINTVL: 10,
        socket.TCP_KEEPCNT: 5,
    },
    health_check_interval=30,
)

def _redis():
    return redis.Redis(connection_pool=_pool)

PROVISION_QUEUE = "infra:provision"
DESTROY_QUEUE = "infra:destroy"
LOCK_PREFIX = "lock:infra:"
LOCK_TTL = int(os.environ.get("INFRA_DEDUP_LOCK_TTL", "7200"))
if LOCK_TTL <= 0:
    raise ValueError(f"INFRA_DEDUP_LOCK_TTL must be a positive number of seconds, got {LOCK_TTL}")


class InfraQueue:
    @staticmethod
    def enqueue_provision(infra_id: str, priority: int = 0, retry_count: int = 0):
        lock_key = f"{LOCK_PREFIX}{infra_id}"
        if _redis().exists(lock_key):
            logger.warning(f"Job {infra_id} already queued or processing, skipping")
            return False

        job = {"infra_id": infra_id, "action": "provision", "priority": priority, "retry_count": retry_count}
        _redis().rpush(PROVISION_QUEUE, json.dumps(stamp_job(job)))
        _redis().setex(lock_key, LOCK_TTL, "queued")
        logger.info(f"Enqueued provision job for {infra_id} (retry_count={retry_count})")
        return True
    
    @staticmethod
    def enqueue_destroy(infra_id: str):
        lock_key = f"{LOCK_PREFIX}{infra_id}"
        if _redis().exists(lock_key):
            logger.warning(f"Destroy job {infra_id} already queued or processing, skipping")
            return False
        job = {"infra_id": infra_id, "action": "destroy"}
        _redis().rpush(DESTROY_QUEUE, json.dumps(stamp_job(job)))
        _redis().setex(lock_key, LOCK_TTL, "queued")
        logger.info(f"Enqueued destroy job for {infra_id}")
        return True

    @staticmethod
    def enqueue_nuke(infra_id: str):
        lock_key = f"{LOCK_PREFIX}{infra_id}"
        if _redis().exists(lock_key):
            logger.warning(f"Nuke job {infra_id} already queued or processing, skipping")
            return False
        job = {"infra_id": infra_id, "action": "nuke"}
        _redis().rpush(DESTROY_QUEUE, json.dumps(stamp_job(job)))
        _redis().setex(lock_key, LOCK_TTL, "queued")
        logger.info(f"Enqueued nuke job for {infra_id}")
        return True
    
    @staticmethod
    def dequeue_provision(timeout: int = _BLPOP_TIMEOUT):
        result = redis.Redis(connection_pool=_blocking_pool).blpop(PROVISION_QUEUE, timeout=timeout)
        if result:
            _, job_data = result
            return json.loads(job_data)
        return None

    @staticmethod
    def dequeue_destroy(timeout: int = _BLPOP_TIMEOUT):
        if timeout == 0:
            result = _redis().lpop(DESTROY_QUEUE)
            if result:
                return json.loads(result)
            return None
        result = redis.Redis(connection_pool=_blocking_pool).blpop(DESTROY_QUEUE, timeout=timeout)
        if result:
            _, job_data = result
            return json.loads(job_data)
        return None
    
    @staticmethod
    def release_lock(infra_id: str):
        lock_key = f"{LOCK_PREFIX}{infra_id}"
        _redis().delete(lock_key)
        logger.info(f"Released lock for {infra_id}")

    @staticmethod
    def has_lock(infra_id: str) -> bool:
        return bool(_redis().exists(f"{LOCK_PREFIX}{infra_id}"))
    
    @staticmethod
    def acquire_db_lock(infra_id: str, worker_id: str) -> bool:
        from api.models.environment import Environment
        stale_threshold = timezone.now() - timedelta(seconds=DB_LOCK_STALENESS_SECONDS)
        updated = Environment.objects.filter(
            infrastructure_id=infra_id
        ).filter(
            models.Q(locked_by__isnull=True) | models.Q(locked_at__lt=stale_threshold)
        ).update(locked_at=timezone.now(), locked_by=worker_id)
        if not updated:
            logger.warning(f"Infrastructure {infra_id} is already locked")
        return bool(updated)

    @staticmethod
    def refresh_db_lock(infra_id: str, worker_id: str) -> bool:
        from api.models.environment import Environment
        updated = Environment.objects.filter(
            infrastructure_id=infra_id, locked_by=worker_id
        ).update(locked_at=timezone.now())
        return bool(updated)

    @staticmethod
    def release_db_lock(infra_id: str, worker_id: str | None = None):
        from api.models.environment import Environment
        try:
            qs = Environment.objects.filter(infrastructure_id=infra_id)
            if worker_id is not None:
                qs = qs.filter(locked_by=worker_id)
            qs.update(locked_at=None, locked_by=None)
        except Exception as e:
            logger.error(f"Failed to release DB lock for {infra_id}: {e}")

    @staticmethod
    def bump_reap_count(infra_id: str) -> int:
        key = f"reap:count:{infra_id}"
        count = _redis().incr(key)
        _redis().expire(key, DB_LOCK_STALENESS_SECONDS * 4)
        return int(count)

    @staticmethod
    def clear_reap_count(infra_id: str):
        _redis().delete(f"reap:count:{infra_id}")
