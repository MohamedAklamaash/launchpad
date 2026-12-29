from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from api.jobs.lifecycle import run_history
from api.jobs.presentation import cron_preview
from api.services.owner_only import get_owner_authorized_app

DEFAULT_RUNS = 10


@api_view(["POST"])
def application_cron_preview(request):
    body = request.data if isinstance(request.data, dict) else {}
    return Response(cron_preview(str(body.get("schedule") or ""), str(body.get("timezone") or "UTC")))


@api_view(["GET"])
def application_runs(request, app_id):
    try:
        app = get_owner_authorized_app(request.user.id, app_id, request.user)
    except LookupError:
        return Response({"error": "Application not found"}, status=status.HTTP_404_NOT_FOUND)
    except PermissionError:
        return Response({"error": "Unauthorized"}, status=status.HTTP_403_FORBIDDEN)
    try:
        limit = int(request.query_params.get("limit", DEFAULT_RUNS))
    except ValueError:
        return Response({"error": "limit must be a number"}, status=status.HTTP_400_BAD_REQUEST)
    return Response(run_history(app, limit))
