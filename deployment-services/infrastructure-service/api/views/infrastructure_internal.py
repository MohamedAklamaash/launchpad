from api.models.infrastructure import Infrastructure
from django.views.decorators.csrf import csrf_exempt
from rest_framework import serializers, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


class ExitStatusQuerySerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def infrastructure_exit_status(request):
    query = ExitStatusQuerySerializer(data=request.query_params)
    if not query.is_valid():
        return Response({"error": "Invalid request", "details": query.errors}, status=status.HTTP_400_BAD_REQUEST)

    infra = Infrastructure.objects.filter(id=query.validated_data["infrastructure_id"]).first()
    if infra is None:
        return Response({"error": "Infrastructure not found"}, status=status.HTTP_404_NOT_FOUND)

    return Response({
        "infrastructure_id": str(infra.id),
        "exited_at": infra.exited_at.isoformat() if infra.exited_at else None,
    }, status=status.HTTP_200_OK)
