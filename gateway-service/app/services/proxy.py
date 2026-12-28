import logging

import httpx
from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from app.core.config import settings
from app.services.upstream_headers import build_upstream_headers

logger = logging.getLogger(__name__)

STREAM_TIMEOUT = httpx.Timeout(connect=5.0, read=35.0, write=10.0, pool=5.0)
DEFAULT_TIMEOUT = 10.0
# Customer-run onboarding scripts post once and cannot be retried blindly (their token is single-use).
# The callback proves the new cloud access synchronously (AssumeRoleWithWebIdentity with IAM's
# eventual-consistency retries, a cluster connection check) and has been seen to take just over 10 s;
# Caddy and Cloudflare allow far longer, so give it the time instead of answering 504 to a success.
CALLBACK_TIMEOUT = 90.0
# The Delete-everything dry run lists the account before the dialog opens. On a bring-your-own
# cluster in agent mode every listing call travels through the agent's long poll, so one plan
# costs several poll round trips and took over 10 s on a real cluster (the dialog then showed a
# 504 for a plan that finished). Same reasoning as the callbacks: a long read, not a failure.
PLAN_TIMEOUT = 90.0
STREAM_RESPONSE_HEADERS = ("cache-control", "x-accel-buffering", "x-request-id")


async def proxy_request(url: str, request: Request, timeout: float = DEFAULT_TIMEOUT) -> Response:
    async with httpx.AsyncClient() as client:
        method = request.method
        headers = build_upstream_headers(request)

        body = await request.body()
        
        try:
            response = await client.request(
                method=method,
                url=url,
                headers=headers,
                params=request.query_params,
                content=body,
                timeout=timeout,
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
    headers = build_upstream_headers(request)
    headers.pop("accept-encoding", None)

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
