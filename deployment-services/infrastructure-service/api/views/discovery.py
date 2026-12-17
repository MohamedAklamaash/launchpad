import logging
from dataclasses import asdict

from api.cloud_providers.discovery import CATEGORIES, DiscoveryUnavailable
from api.services import discovery_service
from django.conf import settings
from django.http import HttpRequest
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from shared.errors.exception import HttpError
from shared.ratelimit import rate_limited
from shared.ratelimit.budget import customer_call_budget

logger = logging.getLogger(__name__)


def _error_response(e: Exception):
    if isinstance(e, discovery_service.InfrastructureNotConnectedError):
        return Response({'error': str(e), 'code': 'infrastructure_not_connected'}, status=status.HTTP_409_CONFLICT)
    if isinstance(e, discovery_service.DiscoveryNotSupportedError | DiscoveryUnavailable):
        return Response({'error': str(e), 'code': 'discovery_unavailable'}, status=status.HTTP_409_CONFLICT)
    if isinstance(e, discovery_service.DiscoveryFailedError):
        return Response({'error': str(e), 'code': 'discovery_failed'}, status=status.HTTP_502_BAD_GATEWAY)
    if isinstance(e, LookupError):
        return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
    if isinstance(e, PermissionError):
        return Response({'error': str(e)}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(e, ValueError):
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    logger.error("Unhandled inventory view error", exc_info=e)
    return Response({'error': 'Internal error'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


def _bool_param(raw):
    if raw is None or raw == "":
        return None
    value = str(raw).strip().lower()
    if value in ("1", "true", "yes", "managed"):
        return True
    if value in ("0", "false", "no", "existing"):
        return False
    raise ValueError("managed must be true or false")


def _int_param(request, name, default):
    raw = request.GET.get(name)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None


@extend_schema(
    summary="What already exists in the infrastructure's connected account",
    description=(
        "Read-only inventory of the account: Kubernetes clusters, container services, databases and "
        "load balancers, each flagged as Launchpad-managed or pre-existing, with a console link. Any "
        "organization member can read it (viewer and up). Served from a cached snapshot until its TTL "
        "passes; `refresh=1` reads the account again under its own rate budget. Scans the "
        "infrastructure's region plus the regions in `regions=` (comma list, from the provider's "
        "catalog, capped), never the provider's whole list. Filters and pagination apply to the cached "
        "rows. `cached=1` serves the fresh snapshot or answers 204 without reading the account. A "
        "service the role may not read is reported per section as `access.status=denied` "
        "with the actions to grant; secrets are never read."
    ),
    parameters=[
        OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH),
        OpenApiParameter("refresh", OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("cached", OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False,
                         description="Serve the fresh snapshot or answer 204; never read the account."),
        OpenApiParameter("regions", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("category", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description=", ".join(CATEGORIES)),
        OpenApiParameter("region", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("managed", OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("q", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("page", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("page_size", OpenApiTypes.INT, OpenApiParameter.QUERY, required=False),
    ],
    responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT,
               409: OpenApiTypes.OBJECT, 429: OpenApiTypes.OBJECT, 502: OpenApiTypes.OBJECT},
    methods=["GET"],
)
@csrf_exempt
@api_view(['GET'])
@rate_limited('discovery', limit=settings.RATE_BUDGET_DISCOVERY_LIMIT,
              window=settings.RATE_BUDGET_DISCOVERY_WINDOW_SECONDS)
def infrastructure_inventory(request: HttpRequest, infra_id):
    try:
        refresh = bool(_bool_param(request.GET.get('refresh')))
        category = request.GET.get('category') or None
        if category and category not in CATEGORIES:
            raise ValueError(f"category must be one of {', '.join(CATEGORIES)}")
        managed = _bool_param(request.GET.get('managed'))
        page = _int_param(request, 'page', 1)
        page_size = _int_param(request, 'page_size', discovery_service.DEFAULT_PAGE_SIZE)
        regions = [r for r in (request.GET.get('regions') or '').split(',') if r.strip()]

        if refresh:
            try:
                retry_after = customer_call_budget(
                    request.user.id, 'discovery-refresh',
                    settings.RATE_BUDGET_DISCOVERY_REFRESH_LIMIT, settings.RATE_BUDGET_DISCOVERY_REFRESH_WINDOW_SECONDS,
                )
            except HttpError as e:
                return Response({'error': e.message}, status=e.status_code)
            if retry_after is not None:
                return Response(
                    {'error': 'You refreshed this inventory a moment ago. Try again shortly.',
                     'code': 'refresh_too_soon', 'retry_after_seconds': retry_after},
                    status=status.HTTP_429_TOO_MANY_REQUESTS, headers={'Retry-After': str(retry_after)},
                )

        cached_only = bool(_bool_param(request.GET.get('cached'))) and not refresh
        inventory, cached, meta = discovery_service.get_inventory(
            request.user, infra_id, regions=regions, refresh=refresh, cached_only=cached_only,
        )
        if inventory is None:
            # cached=1 and nothing fresh: the caller decides whether to trigger a read.
            return Response(status=status.HTTP_204_NO_CONTENT)
        rows = discovery_service.filter_items(
            inventory, category=category, region=request.GET.get('region') or None, managed=managed,
            query=request.GET.get('q'),
        )
        page_data = discovery_service.paginate(rows, page, page_size)
        port = meta["port"]
        return Response({
            'infrastructure_id': str(meta["infrastructure"].id),
            'provider': inventory.provider,
            'account_id': inventory.account_id,
            'regions_scanned': list(inventory.regions_scanned),
            'default_regions': meta["default_regions"],
            'available_regions': meta["available_regions"],
            'fetched_at': inventory.fetched_at,
            'cached': cached,
            'ttl_seconds': meta["ttl_seconds"],
            'simulated': inventory.simulated,
            'partial': inventory.partial,
            'summary': inventory.summary(),
            'sections': [
                {
                    'category': s.category, 'label': s.label, 'count': len(s.items), 'truncated': s.truncated,
                    'access': [asdict(a) for a in s.access], 'denied': s.denied,
                    'actions': list(port.actions_for(s.category)),
                }
                for s in inventory.sections
            ],
            'read_actions': list(port.required_actions()),
            'denied_actions': discovery_service.denied_actions(inventory),
            'filters': {'category': category, 'region': request.GET.get('region') or None,
                        'managed': managed, 'q': request.GET.get('q') or None},
            'page': {'number': page_data['number'], 'size': page_data['size'], 'total': page_data['total']},
            'items': [asdict(item) for item in page_data['items']],
        })
    except Exception as e:
        return _error_response(e)


@extend_schema(
    summary="Inventory counts across the organization's connected accounts",
    description="From cached snapshots only; never reads a cloud account. Accounts with no snapshot yet "
                "are listed in accounts_unscanned.",
    responses={200: OpenApiTypes.OBJECT},
    methods=["GET"],
)
@csrf_exempt
@api_view(['GET'])
@rate_limited('discovery', limit=settings.RATE_BUDGET_DISCOVERY_LIMIT,
              window=settings.RATE_BUDGET_DISCOVERY_WINDOW_SECONDS)
def inventory_summary(request: HttpRequest):
    try:
        return Response(discovery_service.org_summary(request.user))
    except Exception as e:
        return _error_response(e)
