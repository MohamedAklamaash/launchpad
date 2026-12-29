import logging

import redis.asyncio as redis
from constants import is_rate_limit_exempt
from fastapi import HTTPException, Request

from app.core.client_ip import client_ip as _client_ip
from app.core.config import settings

logger = logging.getLogger("api.rate_limiter")

_pool = redis.ConnectionPool.from_url(
    settings.REDIS_URL,
    encoding="utf-8",
    decode_responses=True,
    max_connections=20,
)


class RateLimiter:
    def __init__(self):
        self.redis = redis.Redis(connection_pool=_pool)

    async def check_rate_limit(self, request: Request):
        if is_rate_limit_exempt(request.method, request.url.path):
            return

        key = f"rate_limit:{_client_ip(request)}"
        try:
            async with self.redis.pipeline() as pipe:
                pipe.incr(key)
                pipe.ttl(key)
                count, ttl = await pipe.execute()

            if ttl == -1:
                await self.redis.expire(key, settings.RATE_LIMIT_WINDOW_SECONDS)

            if count > settings.MAX_USER_REQUESTS:
                retry_after = ttl if ttl > 0 else settings.RATE_LIMIT_WINDOW_SECONDS
                raise HTTPException(
                    status_code=429,
                    detail="Too Many Requests",
                    headers={"Retry-After": str(retry_after)},
                )

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Rate limiting error: {e}")

    async def close(self):
        await _pool.aclose()
