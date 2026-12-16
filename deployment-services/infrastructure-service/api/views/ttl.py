"""Trial mode API (api/services/ttl.py): set, extend or clear one infrastructure's timer, and the
organization's default for new infrastructures."""
from api.services import ttl
from api.services.infrastructure import InfrastructureService
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import (
    Capability,
    find_infra_with_capability,
    orgs_enabled,
    require_token_org_capability,
)
from django.http import HttpRequest
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

_service = InfrastructureService()


def _deletable_infra(request, infra_id):
    if orgs_enabled():
        return find_infra_with_capability(request.user, infra_id, Capability.DELETE_INFRASTRUCTURE)
    infra = _service.repo.get_by_id(request.user.id, infra_id)
    if infra and not InfrastructurePermissions.can_delete_infrastructure(infra, request.user.id):
        raise PermissionError("Only the infrastructure owner can change when it is deleted")
    return infra


@extend_schema(
    summary="Set, extend or clear the trial timer (auto-delete)",
    description=(
        "Body {hours: N} deletes this infrastructure, with everything Launchpad created, N hours from "
        "now unless extended again (1-720); {extend_hours: N} adds N hours to the time left (capped "
        "at 720 from now); {hours: null} turns it off. Warning emails go out "
        "TTL_WARNING_HOURS before it fires."
    ),
    parameters=[OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH)],
    responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 403: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT},
)
@api_view(['POST'])
def infrastructure_ttl(request: HttpRequest, infra_id):
    try:
        infra = _deletable_infra(request, infra_id)
        if infra is None:
            return Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
        if infra.exited_at is not None:
            return Response({'error': 'This infrastructure has exited'}, status=status.HTTP_409_CONFLICT)
        body = request.data if isinstance(request.data, dict) else {}
        if body.get("extend_hours") is not None:
            if infra.expires_at is None:
                raise ValueError("this infrastructure has no timer to extend; set one with hours")
            return Response(ttl.extend_ttl(infra, ttl.parse_hours(body["extend_hours"])))
        hours = ttl.parse_hours(body.get("hours"))
    except PermissionError as e:
        return Response({'error': str(e)}, status=status.HTTP_403_FORBIDDEN)
    except ValueError as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(ttl.set_ttl(infra, hours))


@extend_schema(
    summary="The organization's default trial timer for new infrastructures",
    description="GET reads it; PUT {default_ttl_hours: N|null} sets it (owner/admin). Off by default.",
    responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 403: OpenApiTypes.OBJECT},
)
@api_view(['GET', 'PUT'])
def organization_ttl_default(request: HttpRequest):
    if not orgs_enabled():
        return Response({'error': 'Organizations are not enabled'}, status=status.HTTP_404_NOT_FOUND)
    capability = Capability.VIEW if request.method == 'GET' else Capability.DELETE_INFRASTRUCTURE
    try:
        org_id, _role = require_token_org_capability(request.user, capability)
    except LookupError as e:
        return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
    except PermissionError as e:
        return Response({'error': str(e)}, status=status.HTTP_403_FORBIDDEN)
    if request.method == 'GET':
        return Response({"organization_id": str(org_id), "default_ttl_hours": ttl.org_default_hours(org_id)})
    try:
        hours = ttl.parse_hours(request.data.get("default_ttl_hours") if isinstance(request.data, dict) else None)
    except ValueError as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(ttl.set_org_default(org_id, hours, request.user.id))
