from fastapi import Request

from app.core.client_ip import client_ip
from app.core.config import settings


def build_upstream_headers(request: Request) -> dict[str, str]:
    headers = dict(request.headers)
    headers["x-forwarded-for"] = client_ip(request)
    headers["x-forwarded-proto"] = request.url.scheme
    headers["x-forwarded-host"] = request.headers.get("host", "")
    headers.pop("host", None)
    headers.pop("content-length", None)
    headers.pop("connection", None)
    headers.pop("x-internal-token", None)
    headers.pop("X-INTERNAL-TOKEN", None)
    headers["X-INTERNAL-TOKEN"] = settings.INTERNAL_API_TOKEN
    return headers
