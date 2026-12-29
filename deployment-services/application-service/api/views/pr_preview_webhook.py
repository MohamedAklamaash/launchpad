import hashlib
import logging

from rest_framework import status
from rest_framework.response import Response
from shared.errors.exception import HttpError
from shared.kill_switch import PlatformPaused
from shared.ratelimit.quota import QuotaExceeded

from api.services.deploy_quota import quota_exceeded_response
from api.services.deployment_queue import DeploymentQueue
from api.services.pr_preview_event import parse_pull_request_event
from api.services.pr_preview_service import handle_pull_request

logger = logging.getLogger(__name__)

DEDUP_SECONDS = 3600


def handle_pull_request_delivery(payload, raw_body: bytes, app) -> Response:
    event = parse_pull_request_event(payload)
    if event is None:
        return Response({"error": "Invalid payload"}, status=status.HTTP_400_BAD_REQUEST)

    dedup_key = f"gh:webhook:body:{app.id}:{hashlib.sha256(raw_body).hexdigest()}"
    if event.builds and _already_seen(dedup_key):
        return Response({"status": "duplicate", "application_id": str(app.id)}, status=status.HTTP_200_OK)

    try:
        outcome = handle_pull_request(app, event)
    except (QuotaExceeded, PlatformPaused) as e:
        logger.warning("Preview for app %s not built: %s", app.id, e)
        _forget(dedup_key)
        return quota_exceeded_response(e)
    except HttpError:
        _forget(dedup_key)
        return Response({"error": "Rate limiter unavailable"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except Exception:
        logger.exception("Preview for app %s failed to queue", app.id)
        _forget(dedup_key)
        return Response({"error": "Failed to queue the preview"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    body = {"status": outcome.status, "preview": True, "application_id": str(app.id)}
    if outcome.reason:
        body["reason"] = outcome.reason
    if outcome.application_id:
        body["preview_application_id"] = outcome.application_id
    code = status.HTTP_202_ACCEPTED if outcome.status == "accepted" else status.HTTP_200_OK
    return Response(body, status=code)


def _already_seen(key: str) -> bool:
    try:
        return not DeploymentQueue.get_redis().set(key, "1", nx=True, ex=DEDUP_SECONDS)
    except Exception:
        logger.warning("Pull request webhook dedup check failed; proceeding")
        return False


def _forget(key: str) -> None:
    try:
        DeploymentQueue.get_redis().delete(key)
    except Exception:
        logger.warning("Pull request webhook could not release its dedup key")
