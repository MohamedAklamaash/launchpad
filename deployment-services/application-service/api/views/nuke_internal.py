from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.services.application_service import ApplicationService


class NukeApplicationsRequestSerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()


@extend_schema(exclude=True)
@csrf_exempt
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def nuke_applications(request):
    body = NukeApplicationsRequestSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)

    result = ApplicationService().nuke_applications_for_infrastructure(
        str(body.validated_data["infrastructure_id"])
    )
    return Response(result, status=status.HTTP_200_OK)


@extend_schema(exclude=True)
@csrf_exempt
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def teardown_inventory(request):
    body = NukeApplicationsRequestSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)
    result = ApplicationService().teardown_inventory_for_infrastructure(
        str(body.validated_data["infrastructure_id"])
    )
    return Response(result, status=status.HTTP_200_OK)
