from api.services.cost_hints import cost_hints, running_costs
from api.services.infrastructure import InfrastructureService
from api.services.org_authz import (
    Capability,
    find_infra_with_capability,
    org_infrastructures,
    orgs_enabled,
)
from django.http import HttpRequest
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

_service = InfrastructureService()


def _visible_infra(request, infra_id):
    if orgs_enabled():
        return find_infra_with_capability(request.user, infra_id, Capability.VIEW)
    return _service.repo.get_by_id(request.user.id, infra_id)


@extend_schema(
    summary="Estimated cost per day and idle hint for one infrastructure",
    description=(
        "Estimate from Launchpad's price data (list prices, `as_of` dated): the always-on baseline of "
        "the compute target, its databases and its apps. `idle` is true when it costs money and has "
        "had no deploy for IDLE_HINT_DAYS."
    ),
    parameters=[OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH)],
    responses={200: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT},
)
@api_view(['GET'])
def infrastructure_cost_hints(request: HttpRequest, infra_id):
    infra = _visible_infra(request, infra_id)
    if infra is None:
        return Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(cost_hints(infra))


@extend_schema(
    summary="What is still running and what it costs per day",
    description="Every infrastructure the caller can see, with its estimated cost per day; demo ones are marked simulated and left out of the total.",
    responses={200: OpenApiTypes.OBJECT},
)
@api_view(['GET'])
def infrastructure_running_costs(request: HttpRequest):
    infras = org_infrastructures(request.user) if orgs_enabled() else _service.repo.get_all_for_user(request.user.id)
    return Response(running_costs(infras))
