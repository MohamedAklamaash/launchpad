from api.services.custom_domain_service import CustomDomainService
from django.views.decorators.csrf import csrf_exempt
from rest_framework import serializers, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

custom_domain_service = CustomDomainService()


class DisableForApplicationRequestSerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()
    application_id = serializers.UUIDField()


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def custom_domain_disable_for_application(request):
    body = DisableForApplicationRequestSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)

    custom_domain_service.disable_for_application(
        body.validated_data["infrastructure_id"], body.validated_data["application_id"],
    )
    return Response({"ok": True}, status=status.HTTP_200_OK)
