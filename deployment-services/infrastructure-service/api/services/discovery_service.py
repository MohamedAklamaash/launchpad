"""Read-only inventory of a connected account: who may see it, which regions one run may
touch, the snapshot cache, and filtering/pagination over the cached rows. Provider work is
the DiscoveryPort's (api/cloud_providers/discovery.py); nothing here names a provider."""
import logging
import uuid
from datetime import timedelta

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.discovery import (
    ACCESS_DENIED,
    CATEGORIES,
    DiscoveryScope,
    DiscoveryUnavailable,
    Inventory,
)
from api.cloud_providers.registry import adapter_for
from api.models.discovery_snapshot import DiscoverySnapshot
from api.models.infrastructure import Infrastructure
from api.services.org_authz import (
    Capability,
    get_infra_with_capability,
    org_infrastructures,
    orgs_enabled,
)
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE, is_production_deploy

logger = logging.getLogger(__name__)

MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50


class InfrastructureNotConnectedError(Exception):
    pass


class DiscoveryNotSupportedError(Exception):
    pass


class DiscoveryFailedError(Exception):
    """The account could not be read at all (the session could not be opened, or the port raised)."""


def _infra_for(user, infra_id) -> Infrastructure:
    if orgs_enabled():
        return get_infra_with_capability(user, infra_id, Capability.VIEW)
    try:
        uuid.UUID(str(infra_id))
    except (TypeError, ValueError):
        raise LookupError("Infrastructure not found") from None
    infra = Infrastructure.objects.filter(id=infra_id).first()
    if infra is None:
        raise LookupError("Infrastructure not found")
    if str(infra.user_id) != str(user.id) and not infra.invited_users.filter(id=user.id).exists():
        raise LookupError("Infrastructure not found")
    return infra


def resolve_regions(adapter, infra, requested) -> tuple:
    """The infrastructure's own region plus the ones the user asked for, each from the
    provider's catalog, capped. Never the provider's whole list."""
    default = tuple(r for r in adapter.discovery_regions(infra) if r)
    if not requested:
        return default
    known = set(adapter.catalog.region_ids())
    extra = []
    for raw in requested:
        region = str(raw or "").strip()
        if not region:
            continue
        if region not in known:
            raise ValueError(f"{region!r} is not a {adapter.label} region")
        if region not in default and region not in extra:
            extra.append(region)
    regions = default + tuple(extra)
    limit = settings.DISCOVERY_MAX_REGIONS
    if len(regions) > limit:
        raise ValueError(f"Discovery scans at most {limit} regions per run")
    return regions


def _regions_key(regions) -> str:
    return ",".join(regions) or "-"


def _fresh(snapshot) -> bool:
    ttl = timedelta(seconds=settings.DISCOVERY_CACHE_TTL_SECONDS)
    return snapshot is not None and snapshot.fetched_at + ttl > timezone.now()


def _run(adapter, port, infra, scope: DiscoveryScope) -> Inventory:
    if infra.is_mock or settings.DEMO_MODE:
        return port.demo_inventory(infra, scope)
    try:
        credentials = adapter.discovery_credentials(infra)
    except ProvisioningUnavailable as e:
        # The provider's own, customer-safe reason this account cannot be reached right now.
        raise DiscoveryUnavailable(str(e)) from e
    except Exception as e:
        logger.warning("discovery: could not open a session for infra %s: %s", infra.id, type(e).__name__)
        raise DiscoveryFailedError(
            f"Launchpad could not open a session in your {adapter.label} account. "
            "Check the connection on the infrastructure page, then refresh."
        ) from e
    try:
        return port.discover(infra, credentials, scope)
    except DiscoveryUnavailable:
        raise
    except Exception as e:
        logger.exception("discovery failed for infra %s", infra.id)
        raise DiscoveryFailedError("Launchpad could not read your account. Try again in a minute.") from e


def get_inventory(user, infra_id, *, regions=(), refresh=False, cached_only=False) -> tuple[Inventory | None, bool, dict]:
    """The inventory for one infrastructure: from the snapshot cache when fresh, otherwise a
    new read. Returns (inventory, cached, meta); with cached_only, (None, False, meta) when
    there is no fresh snapshot, so a card can show "not read yet" without reading the account."""
    infra = _infra_for(user, infra_id)
    adapter = adapter_for(infra.cloud_provider)
    port = adapter.discovery_port() if adapter is not None else None
    if port is None:
        raise DiscoveryNotSupportedError(
            f"Listing existing resources is not available for {adapter.label if adapter else infra.cloud_provider} yet."
        )
    if infra.is_mock and is_production_deploy():
        raise InfrastructureNotConnectedError(DEMO_INFRASTRUCTURE_MESSAGE)
    if not infra.is_cloud_authenticated:
        raise InfrastructureNotConnectedError(
            "Connect this infrastructure first: run the onboarding command from the infrastructure page."
        )

    scope_regions = resolve_regions(adapter, infra, regions)
    key = _regions_key(scope_regions)
    meta = {
        "infrastructure": infra, "adapter": adapter, "port": port,
        "available_regions": list(adapter.catalog.region_ids()),
        "default_regions": [r for r in adapter.discovery_regions(infra) if r],
        "ttl_seconds": settings.DISCOVERY_CACHE_TTL_SECONDS,
    }
    snapshot = DiscoverySnapshot.objects.filter(infrastructure=infra, regions_key=key).first()
    if not refresh and _fresh(snapshot):
        return Inventory.from_dict(snapshot.payload), True, meta
    if cached_only:
        return None, False, meta

    scope = DiscoveryScope(
        regions=scope_regions, timeout_seconds=settings.DISCOVERY_TIMEOUT_SECONDS,
        max_items_per_section=settings.DISCOVERY_MAX_ITEMS_PER_SECTION,
    )
    inventory = _run(adapter, port, infra, scope)
    payload = inventory.to_dict()
    now = timezone.now()
    try:
        with transaction.atomic():
            DiscoverySnapshot.objects.update_or_create(
                infrastructure=infra, regions_key=key, defaults={"payload": payload, "fetched_at": now},
            )
    except IntegrityError:
        DiscoverySnapshot.objects.filter(infrastructure=infra, regions_key=key).update(payload=payload, fetched_at=now)
    return inventory, False, meta


def filter_items(inventory: Inventory, *, category=None, region=None, managed=None, query=None) -> list:
    """Rows from the cached inventory matching the dashboard's filters, in section order."""
    needle = (query or "").strip().lower()
    rows = []
    for section in inventory.sections:
        if category and section.category != category:
            continue
        for item in section.items:
            if region and item.region != region:
                continue
            if managed is not None and item.launchpad_managed != managed:
                continue
            if needle and needle not in f"{item.name} {item.id} {item.kind} {item.status or ''}".lower():
                continue
            rows.append(item)
    return rows


def paginate(rows, page: int, page_size: int) -> dict:
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    page = max(1, int(page))
    start = (page - 1) * page_size
    return {
        "number": page, "size": page_size, "total": len(rows),
        "items": rows[start:start + page_size],
    }


def denied_actions(inventory: Inventory) -> list:
    actions = []
    for section in inventory.sections:
        for access in section.access:
            if access.status == ACCESS_DENIED:
                actions.extend(a for a in access.actions if a not in actions)
    return actions


def org_summary(user) -> dict:
    """Counts across the organization's connected accounts, from cached snapshots only
    (the Overview card never triggers a read of a cloud account)."""
    queryset = org_infrastructures(user) if orgs_enabled() else Infrastructure.objects.filter(user_id=user.id)
    infras = list(queryset.filter(is_cloud_authenticated=True, exited_at__isnull=True))
    snapshots = {
        s.infrastructure_id: s
        for s in DiscoverySnapshot.objects.filter(infrastructure__in=infras).order_by("fetched_at")
    }
    counts = dict.fromkeys(CATEGORIES, 0)
    managed = 0
    accounts = 0
    unscanned = []
    simulated = False
    for infra in infras:
        snapshot = snapshots.get(infra.id)
        if snapshot is None:
            unscanned.append(str(infra.id))
            continue
        inventory = Inventory.from_dict(snapshot.payload)
        accounts += 1
        simulated = simulated or inventory.simulated
        for section in inventory.sections:
            counts[section.category] += len(section.items)
            managed += sum(1 for item in section.items if item.launchpad_managed)
    return {
        "accounts_scanned": accounts,
        "accounts_unscanned": unscanned,
        "counts": counts,
        "launchpad_managed": managed,
        "existing": sum(counts.values()) - managed,
        "simulated": simulated,
    }
