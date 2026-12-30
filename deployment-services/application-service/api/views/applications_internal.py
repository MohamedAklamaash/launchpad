import uuid

from django.db.models import Max
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.jobs import cron
from api.models.application import Application

MIRROR_FIELDS = (
    "id", "infrastructure_id", "name", "user_id", "alloted_cpu", "alloted_memory",
    "machine_size", "status", "is_sleeping", "kind", "job_config",
)


def _job_usage(row) -> dict:
    """What a cost estimate needs of a cron app: runs a day and the per-run time limit."""
    config = row.get("job_config") or {}
    if row.get("kind") != "cron" or not config.get("schedule"):
        return {}
    try:
        runs = cron.runs_per_day(config["schedule"])
    except cron.CronError:
        return {}
    return {"runs_per_day": runs, "timeout_seconds": config.get("timeout_seconds")}


@extend_schema(exclude=True)
@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def applications_for_mirror(request):
    """The source of truth infrastructure-service reconciles its Application mirror against.
    Reached only with X-INTERNAL-TOKEN (no gateway route); optional ?infrastructure_id= or
    ?infrastructure_ids=a,b filter."""
    rows = Application.objects.order_by("id")
    infrastructure_id = request.query_params.get("infrastructure_id")
    infrastructure_ids = request.query_params.get("infrastructure_ids")
    try:
        if infrastructure_id:
            rows = rows.filter(infrastructure_id=uuid.UUID(infrastructure_id))
        if infrastructure_ids:
            rows = rows.filter(infrastructure_id__in=[uuid.UUID(i) for i in infrastructure_ids.split(",")])
    except ValueError:
        return Response({"error": "infrastructure ids must be UUIDs"}, status=status.HTTP_400_BAD_REQUEST)
    rows = rows.annotate(last_deployed_at=Max("deployments__created_at"))
    applications = [
        {
            **{k: v for k, v in row.items() if k != "job_config"}, **_job_usage(row),
            "id": str(row["id"]), "infrastructure_id": str(row["infrastructure_id"]), "user_id": str(row["user_id"]),
            "last_deployed_at": row["last_deployed_at"].isoformat() if row["last_deployed_at"] else None,
        }
        for row in rows.values(*MIRROR_FIELDS, "last_deployed_at")
    ]
    return Response({"applications": applications, "count": len(applications)})
