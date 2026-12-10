import logging

import httpx
from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from app.core.config import settings

logger = logging.getLogger(__name__)

STREAM_TIMEOUT = httpx.Timeout(connect=5.0, read=35.0, write=10.0, pool=5.0)
STREAM_RESPONSE_HEADERS = ("cache-control", "x-accel-buffering", "x-request-id")


async def proxy_request(url: str, request: Request) -> Response:
    async with httpx.AsyncClient() as client:
        method = request.method
        headers = dict(request.headers)
        
        headers["x-forwarded-for"] = request.client.host if request.client else "unknown"
        headers["x-forwarded-proto"] = request.url.scheme
        headers["x-forwarded-host"] = request.headers.get("host", "")
        
        headers.pop("host", None)
        headers.pop("content-length", None)
        headers.pop("connection", None)
        headers.pop("x-internal-token", None)
        headers.pop("X-INTERNAL-TOKEN", None)
        headers["X-INTERNAL-TOKEN"] = settings.INTERNAL_API_TOKEN
        
        body = await request.body()
        
        try:
            response = await client.request(
                method=method,
                url=url,
                headers=headers,
                params=request.query_params,
                content=body,
                timeout=10.0,
                follow_redirects=False
            )
            
            exclude_headers = ["content-encoding", "content-length", "transfer-encoding", "connection"]
            proxied = Response(content=response.content, status_code=response.status_code)
            for k, v in response.headers.multi_items():
                if k.lower() in exclude_headers:
                    continue
                if k.lower() == "location":
                    for service_url in [settings.AUTH_SERVICE_URL, settings.USER_SERVICE_URL, settings.NOTIFICATION_SERVICE_URL, settings.APPLICATION_SERVICE_URL, settings.INFRASTRUCTURE_SERVICE_URL, settings.PAYMENT_SERVICE_URL]:
                        if v.startswith(service_url):
                            v = v.replace(service_url, str(request.base_url).rstrip("/"))
                            break
                proxied.headers.append(k, v)

            return proxied
        except httpx.TimeoutException:
            return Response(content="Gateway Timeout", status_code=504)
        except Exception:
            import json
            logger.exception(f"Error forwarding request to {url}")
            return Response(
                content=json.dumps({"message": "Error forwarding request"}),
                status_code=502,
                media_type="application/json"
            )


async def proxy_stream_request(url: str, request: Request) -> Response:
    headers = dict(request.headers)
    headers["x-forwarded-for"] = request.client.host if request.client else "unknown"
    headers["x-forwarded-proto"] = request.url.scheme
    headers["x-forwarded-host"] = request.headers.get("host", "")

    headers.pop("host", None)
    headers.pop("content-length", None)
    headers.pop("connection", None)
    headers.pop("accept-encoding", None)
    headers.pop("x-internal-token", None)
    headers.pop("X-INTERNAL-TOKEN", None)
    headers["X-INTERNAL-TOKEN"] = settings.INTERNAL_API_TOKEN

    client = httpx.AsyncClient(timeout=STREAM_TIMEOUT)
    try:
        upstream_request = client.build_request(
            "GET", url, headers=headers, params=request.query_params,
        )
        upstream = await client.send(upstream_request, stream=True)
    except httpx.TimeoutException:
        await client.aclose()
        return Response(content="Gateway Timeout", status_code=504)
    except Exception:
        await client.aclose()
        import json
        logger.exception(f"Error forwarding stream request to {url}")
        return Response(
            content=json.dumps({"message": "Error forwarding request"}),
            status_code=502,
            media_type="application/json",
        )

    content_type = upstream.headers.get("content-type", "")
    if upstream.status_code != 200 or not content_type.startswith("text/event-stream"):
        body = await upstream.aread()
        exclude_headers = {"content-encoding", "content-length", "transfer-encoding", "connection"}
        response_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in exclude_headers}
        await upstream.aclose()
        await client.aclose()
        return Response(content=body, status_code=upstream.status_code, headers=response_headers)

    async def body_iterator():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    response_headers = {k: upstream.headers[k] for k in STREAM_RESPONSE_HEADERS if k in upstream.headers}
    return StreamingResponse(
        body_iterator(), status_code=upstream.status_code,
        media_type="text/event-stream", headers=response_headers,
    )
