"""Admin API for the platform kill switch (shared/kill_switch.py). Off (404) until
PLATFORM_ADMIN_TOKEN is set; bearer-authenticated; not routed by the gateway, so it is reached from
the host only (deploy/ec2/RUNBOOK.md)."""
import json
import os

from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from shared import kill_switch
from shared.metrics.ops import _authorized


@csrf_exempt
@require_http_methods(["GET", "POST"])
def kill_switch_view(request):
    token = os.environ.get("PLATFORM_ADMIN_TOKEN", "").strip()
    if not token:
        return HttpResponseNotFound()
    if not _authorized(request, token):
        return HttpResponse(status=401, headers={"WWW-Authenticate": "Bearer"})
    if request.method == "GET":
        return JsonResponse(kill_switch.state())
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "body must be JSON"}, status=400)
    if not isinstance(body.get("paused"), bool):
        return JsonResponse({"error": "`paused` (true/false) is required"}, status=400)
    by = str(body.get("by") or "admin-api")[:120]
    if body["paused"]:
        reason = str(body.get("reason") or "").strip()[:500]
        if not reason:
            return JsonResponse({"error": "`reason` is required to pause the platform"}, status=400)
        return JsonResponse(kill_switch.pause(reason, by))
    return JsonResponse(kill_switch.resume(by))
