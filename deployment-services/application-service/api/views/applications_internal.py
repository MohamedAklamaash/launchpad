import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.models.application import Application

MIRROR_FIELDS = ("id", "infrastructure_id", "name", "user_id", "alloted_cpu", "alloted_memory")


@extend_schema(exclude=True)
@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def applications_for_mirror(request):
    """The source of truth infrastructure-service reconciles its Application mirror against.
    Reached only with X-INTERNAL-TOKEN (no gateway route); optional ?infrastructure_id= filter."""
    rows = Application.objects.order_by("id")
    infrastructure_id = request.query_params.get("infrastructure_id")
    if infrastructure_id:
        try:
            rows = rows.filter(infrastructure_id=uuid.UUID(infrastructure_id))
        except ValueError:
            return Response({"error": "infrastructure_id must be a UUID"}, status=status.HTTP_400_BAD_REQUEST)
    applications = [
        {**row, "id": str(row["id"]), "infrastructure_id": str(row["infrastructure_id"]), "user_id": str(row["user_id"])}
        for row in rows.values(*MIRROR_FIELDS)
    ]
    return Response({"applications": applications, "count": len(applications)})
