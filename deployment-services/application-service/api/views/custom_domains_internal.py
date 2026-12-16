from django.core.exceptions import ValidationError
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

from api.services.custom_domain_routing import (
    CustomDomainAttachError,
    CustomDomainConflict,
    CustomDomainNotFound,
    CustomDomainNotReady,
    SniCapReached,
    attach_custom_domain,
    detach_custom_domain,
)
from api.services.exit_enforcement import (
    InfrastructureBlockedError,
    require_accepts_changes,
)
from api.services.org_authz import Capability, find_app_with_capability, orgs_enabled


class CustomDomainAttachRequestSerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()
    application_id = serializers.UUIDField()
    hostname = serializers.CharField(max_length=255)
    cert_arn = serializers.CharField(max_length=512)
    mode = serializers.ChoiceField(choices=["alb", "cdn"], required=False, default="alb")


class CustomDomainDetachRequestSerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()
    hostname = serializers.CharField(max_length=255)
    infra_tearing_down = serializers.BooleanField(required=False, default=False)


_ERROR_STATUS = {
    CustomDomainNotFound: status.HTTP_404_NOT_FOUND,
    CustomDomainNotReady: status.HTTP_409_CONFLICT,
    CustomDomainConflict: status.HTTP_409_CONFLICT,
    SniCapReached: status.HTTP_409_CONFLICT,
}


@extend_schema(exclude=True)
@csrf_exempt
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def custom_domain_attach(request):
    body = CustomDomainAttachRequestSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)

    from api.models.infrastructure import Infrastructure

    infra = Infrastructure.objects.filter(id=body.validated_data["infrastructure_id"]).first()
    try:
        require_accepts_changes(infra)
    except InfrastructureBlockedError as e:
        return Response({"error": str(e), "code": e.code}, status=status.HTTP_409_CONFLICT)

    try:
        result = attach_custom_domain(**body.validated_data)
    except CustomDomainAttachError as e:
        return Response({"error": str(e), "code": type(e).__name__},
                         status=_ERROR_STATUS.get(type(e), status.HTTP_400_BAD_REQUEST))
    return Response(result, status=status.HTTP_200_OK)


@extend_schema(exclude=True)
@csrf_exempt
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def custom_domain_detach(request):
    body = CustomDomainDetachRequestSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)

    detached = detach_custom_domain(
        body.validated_data["infrastructure_id"], body.validated_data["hostname"],
        infra_tearing_down=body.validated_data["infra_tearing_down"],
    )
    if not detached:
        return Response({"detached": False}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({"detached": True}, status=status.HTTP_200_OK)


@extend_schema(exclude=True)
@api_view(['GET'])
def application_summary_for_custom_domains(request, app_id):
    from api.services.application_service import ApplicationService

    try:
        if orgs_enabled():
            app = find_app_with_capability(request.user, app_id, Capability.CUSTOM_DOMAINS)
        else:
            app = ApplicationService().get_application_details(request.user.id, app_id)
    except PermissionError:
        return Response({"error": "Forbidden"}, status=status.HTTP_403_FORBIDDEN)
    except (ValidationError, ValueError):
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)
    if app is None:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response({"id": str(app.id), "infrastructure_id": str(app.infrastructure_id), "status": app.status})
