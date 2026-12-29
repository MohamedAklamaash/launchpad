from fastapi import Request

from app.core.config import settings


def client_ip(request: Request) -> str:
    hops = settings.RATE_LIMIT_TRUSTED_PROXY_HOPS
    if hops > 0:
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops]
    return request.client.host if request.client else "unknown"
