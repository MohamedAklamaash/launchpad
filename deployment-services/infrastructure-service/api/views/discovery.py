import csv
import io
import logging
from dataclasses import asdict

from api.cloud_providers import findings as findings_module
from api.cloud_providers.actions import ActionError
from api.cloud_providers.discovery import CATEGORIES, FLAGS, DiscoveryUnavailable
from api.services import discovery_service, inventory_action_service
from django.conf import settings
from django.http import HttpRequest, HttpResponse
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
        OpenApiParameter("kind", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description="One resource kind, e.g. ec2:subnet"),
        OpenApiParameter("flag", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description="Rows carrying this SRE signal: " + ", ".join(FLAGS)),
        OpenApiParameter("related_to", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description="Rows that point at this row id (a network, a subnet), plus the row itself"),
        OpenApiParameter("sort", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description="name, status, region, created_at, est_monthly_usd, kind, flags; prefix - for descending"),
        OpenApiParameter("view", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description="`findings` returns the Findings tab (filters: group, severity, region, managed); "
                                     "`topology` with `network=<id>` returns one network with its subnets and their rows"),
        OpenApiParameter("export", OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                         description="`csv` or `json` exports every filtered row (no pagination) as a download"),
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
        flag = request.GET.get('flag') or None
        if flag and flag not in FLAGS:
            raise ValueError(f"flag must be one of {', '.join(FLAGS)}")
        view = request.GET.get('view') or None
        if view and view not in ('findings', 'topology'):
            raise ValueError("view must be findings or topology")
        export = request.GET.get('export') or None
        if export and export not in ('csv', 'json'):
            raise ValueError("export must be csv or json")
        sort = request.GET.get('sort') or None
        descending = bool(sort and sort.startswith('-'))
        sort = sort.lstrip('-') if sort else None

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
        port = meta["port"]
        if view == 'findings':
            findings, summary = discovery_service.findings_for(
                inventory, group=request.GET.get('group') or None, severity=request.GET.get('severity') or None,
                region=request.GET.get('region') or None, managed=managed,
            )
            page_data = discovery_service.paginate(findings, page, page_size)
            return Response({
                'infrastructure_id': str(meta["infrastructure"].id), 'provider': inventory.provider,
                'account_id': inventory.account_id, 'regions_scanned': list(inventory.regions_scanned),
                'fetched_at': inventory.fetched_at, 'cached': cached, 'simulated': inventory.simulated,
                'partial': inventory.partial, 'summary': summary,
                'groups': list(findings_module.GROUPS), 'severities': list(findings_module.SEVERITIES),
                'filters': {'group': request.GET.get('group') or None, 'severity': request.GET.get('severity') or None,
                            'region': request.GET.get('region') or None, 'managed': managed},
                'page': {'number': page_data['number'], 'size': page_data['size'], 'total': page_data['total']},
                'findings': [f.to_dict() for f in page_data['items']],
            })
        if view == 'topology':
            network = request.GET.get('network') or ''
            if not network:
                raise ValueError("topology needs network=<row id>")
            topo = discovery_service.topology(inventory, network)
            return Response({
                'infrastructure_id': str(meta["infrastructure"].id), 'provider': inventory.provider,
                'fetched_at': inventory.fetched_at, 'cached': cached, 'simulated': inventory.simulated,
                'network': asdict(topo['network']),
                'subnets': [{'subnet': asdict(s['subnet']), 'items': [asdict(i) for i in s['items']]} for s in topo['subnets']],
                'unplaced': [asdict(i) for i in topo['unplaced']],
            })
        rows = discovery_service.sort_items(discovery_service.filter_items(
            inventory, category=category, region=request.GET.get('region') or None, managed=managed,
            query=request.GET.get('q'), kind=request.GET.get('kind') or None, flag=flag,
            related_to=request.GET.get('related_to') or None,
        ), sort, descending)
        if export:
            return _export(rows, export, inventory, meta["infrastructure"])
        page_data = discovery_service.paginate(rows, page, page_size)
        findings, findings_summary = discovery_service.findings_for(inventory)
        action_port = meta["adapter"].action_port()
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
            'findings_summary': findings_summary,
            'sections': [
                {
                    'category': s.category, 'label': s.label, 'count': len(s.items), 'truncated': s.truncated,
                    'access': [asdict(a) for a in s.access], 'denied': s.denied, 'unsupported': s.unsupported,
                    'actions': list(port.actions_for(s.category)),
                    'kinds': sorted({i.kind for i in s.items}),
                    'flags': sum(len(i.flags) for i in s.items),
                }
                for s in inventory.sections
            ],
            'read_actions': list(port.required_actions()),
            'denied_actions': discovery_service.denied_actions(inventory),
            'filters': {'category': category, 'region': request.GET.get('region') or None,
                        'managed': managed, 'q': request.GET.get('q') or None, 'kind': request.GET.get('kind') or None,
                        'flag': flag, 'related_to': request.GET.get('related_to') or None,
                        'sort': (('-' if descending else '') + sort) if sort else None},
            'page': {'number': page_data['number'], 'size': page_data['size'], 'total': page_data['total']},
            'items': [_item_dict(item, action_port) for item in page_data['items']],
            'can_act': action_port is not None and inventory_action_service.can_act(request.user, meta["infrastructure"]),
            'action_catalog': inventory_action_service.action_catalog(action_port) if action_port is not None else [],
        })
    except Exception as e:
        return _error_response(e)


def _item_dict(item, action_port) -> dict:
    row = asdict(item)
    row['available_actions'] = [a.to_dict() for a in action_port.availability(item)] if action_port is not None else []
    return row


def _export(rows, fmt, inventory, infra):
    flat = discovery_service.export_rows(rows)
    stamp = inventory.fetched_at.replace(':', '').replace('-', '')[:15]
    filename = f"your-cloud-{inventory.provider}-{inventory.account_id}-{stamp}.{fmt}"
    if fmt == 'json':
        response = Response({
            'infrastructure_id': str(infra.id), 'provider': inventory.provider, 'account_id': inventory.account_id,
            'regions_scanned': list(inventory.regions_scanned), 'fetched_at': inventory.fetched_at,
            'simulated': inventory.simulated, 'items': [asdict(i) for i in rows],
        })
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
    columns = []
    for row in flat:
        for key in row:
            if key not in columns:
                columns.append(key)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction='ignore')
    writer.writeheader()
    for row in flat:
        writer.writerow(row)
    response = HttpResponse(buffer.getvalue(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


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


def _action_error_response(e: Exception):
    if isinstance(e, ActionError):
        body = {'error': str(e), 'code': e.code}
        if e.needs:
            body['needs'] = list(e.needs)
        return Response(body, status=e.http_status)
    return _error_response(e)


@extend_schema(
    summary="Change one resource of the connected account (safe actions only)",
    description=(
        "Start, stop or reboot an EC2 instance; add, change or remove tags; delete an unattached volume, "
        "an unused security group or an unassociated Elastic IP. Owners and admins only. The resource must "
        "be one the inventory has listed, is re-read live before the change, and is refused when Launchpad "
        "manages it (its tags say so). Idempotent: an action whose result already holds answers "
        "`outcome: already`. `confirm_name` is required for deletes. The inventory snapshot is marked stale "
        "so the next read shows the new state. Every attempt is recorded in the audit log."
    ),
    request={"application/json": OpenApiTypes.OBJECT},
    responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 403: OpenApiTypes.OBJECT,
               404: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT, 429: OpenApiTypes.OBJECT, 502: OpenApiTypes.OBJECT},
    methods=["POST"],
)
@csrf_exempt
@api_view(['POST'])
@rate_limited('discovery', limit=settings.RATE_BUDGET_DISCOVERY_LIMIT,
              window=settings.RATE_BUDGET_DISCOVERY_WINDOW_SECONDS)
def infrastructure_inventory_action(request: HttpRequest, infra_id):
    try:
        try:
            retry_after = customer_call_budget(
                request.user.id, 'inventory-action',
                settings.RATE_BUDGET_INVENTORY_ACTION_LIMIT, settings.RATE_BUDGET_INVENTORY_ACTION_WINDOW_SECONDS,
            )
        except HttpError as e:
            return Response({'error': e.message}, status=e.status_code)
        if retry_after is not None:
            return Response(
                {'error': 'Too many changes in a short time. Try again shortly.', 'code': 'rate_limited',
                 'retry_after_seconds': retry_after},
                status=status.HTTP_429_TOO_MANY_REQUESTS, headers={'Retry-After': str(retry_after)},
            )
        return Response(inventory_action_service.perform(request.user, infra_id, request.data))
    except Exception as e:
        return _action_error_response(e)
