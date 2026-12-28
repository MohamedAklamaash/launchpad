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
    with_unsupported,
)
from api.cloud_providers.findings import build_findings, findings_summary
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
    """One read, over the categories this port supports; the others come back as `unsupported`
    sections (data), so a port written for the core four never sees a category it cannot read."""
    supported = tuple(c for c in scope.categories if c in port.supported_categories())
    narrowed = DiscoveryScope(
        regions=scope.regions, categories=supported, timeout_seconds=scope.timeout_seconds,
        max_items_per_section=scope.max_items_per_section, started_at=scope.started_at,
    )
    inventory = _read(adapter, port, infra, narrowed)
    return with_unsupported(inventory, scope.categories, port.section_labels(), provider_label=adapter.label)


def _read(adapter, port, infra, scope: DiscoveryScope) -> Inventory:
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
        # A snapshot written before a category existed still answers with every section (the missing
        # ones as `unsupported`), so the page never meets a tab without a section behind it.
        cached = with_unsupported(Inventory.from_dict(snapshot.payload), CATEGORIES, port.section_labels(),
                                  provider_label=adapter.label)
        return cached, True, meta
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


def _haystack(item) -> str:
    tags = " ".join(f"{k}={v}" for k, v in item.tags.items())
    attributes = " ".join(item.attributes.values())
    relations = " ".join(v for values in item.relations.values() for v in values)
    return f"{item.name} {item.id} {item.kind} {item.status or ''} {attributes} {tags} {relations}".lower()


def filter_items(inventory: Inventory, *, category=None, region=None, managed=None, query=None, kind=None,
                 flag=None, related_to=None) -> list:
    """Rows from the cached inventory matching the dashboard's filters, in section order. `related_to`
    is the id of a row (a network, a subnet) and keeps the rows that point at it, plus the row itself."""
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
            if kind and item.kind != kind:
                continue
            if flag and flag not in item.flags:
                continue
            if related_to and item.id != related_to and not any(related_to in v for v in item.relations.values()):
                continue
            if needle and needle not in _haystack(item):
                continue
            rows.append(item)
    return rows


def sort_items(rows, sort=None, descending=False) -> list:
    """Stable sort of filtered rows by one column: name, status, region, created_at, est_monthly_usd,
    kind, flags (count). Unknown or empty keeps section order."""
    keys = {
        "name": lambda i: (i.name or "").lower(), "status": lambda i: (i.status or "").lower(),
        "region": lambda i: i.region or "", "created_at": lambda i: i.created_at or "",
        "est_monthly_usd": lambda i: i.est_monthly_usd if i.est_monthly_usd is not None else -1.0,
        "kind": lambda i: i.kind, "flags": lambda i: len(i.flags),
    }
    key = keys.get(sort or "")
    if key is None:
        return list(rows)
    return sorted(rows, key=key, reverse=descending)


def findings_for(inventory: Inventory, *, group=None, severity=None, region=None, managed=None) -> tuple[list, dict]:
    """The Findings tab: every flag on every row as a Finding (most severe first), filtered, with
    the counts over the unfiltered list."""
    findings = build_findings(inventory)
    summary = findings_summary(findings)
    filtered = [
        f for f in findings
        if (not group or f.group == group) and (not severity or f.severity == severity)
        and (not region or f.region == region) and (managed is None or f.launchpad_managed == managed)
    ]
    return filtered, summary


def topology(inventory: Inventory, network_id: str) -> dict:
    """One network and everything that points at it (subnets, and per subnet the rows in it), for
    the dashboard's topology view. Provider-neutral: built only from `relations`."""
    from api.cloud_providers.discovery import REL_NETWORK, REL_SUBNET

    rows = [item for section in inventory.sections for item in section.items]
    network = next((r for r in rows if r.id == network_id), None)
    if network is None:
        raise LookupError("No row with that id in this inventory")
    in_network = [r for r in rows if network_id in r.relations.get(REL_NETWORK, ())]
    subnets = [r for r in in_network if r.kind.endswith(":subnet") or r.kind == "subnet"]
    subnet_ids = {s.id for s in subnets}
    by_subnet = {s.id: [] for s in subnets}
    unplaced = []
    for row in in_network:
        if row.id in subnet_ids:
            continue
        placed = False
        for subnet_id in row.relations.get(REL_SUBNET, ()):
            if subnet_id in by_subnet:
                by_subnet[subnet_id].append(row)
                placed = True
        if not placed:
            unplaced.append(row)
    return {"network": network, "subnets": [{"subnet": s, "items": by_subnet[s.id]} for s in subnets],
            "unplaced": unplaced}


def export_rows(rows) -> list[dict]:
    """Flat rows for CSV/JSON export: one line per resource, tags and relations joined."""
    out = []
    for item in rows:
        out.append({
            "category": item.category, "kind": item.kind, "name": item.name, "id": item.id, "region": item.region or "",
            "status": item.status or "", "version": item.version or "", "created_at": item.created_at or "",
            "managed_by_launchpad": "yes" if item.launchpad_managed else "no",
            "est_monthly_usd": "" if item.est_monthly_usd is None else item.est_monthly_usd,
            "flags": " ".join(item.flags),
            "network": " ".join(item.relations.get("network", ())), "subnets": " ".join(item.relations.get("subnet", ())),
            "firewalls": " ".join(item.relations.get("firewall", ())),
            **{f"attr:{k}": v for k, v in sorted(item.attributes.items())},
            **{f"count:{k}": v for k, v in sorted(item.counts.items())},
            **{f"tag:{k}": v for k, v in sorted(item.tags.items())},
            "console_url": item.console_url or "",
        })
    return out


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
    findings_total = {"total": 0, "high": 0, "medium": 0, "cost_leak_monthly_usd": 0.0}
    for infra in infras:
        snapshot = snapshots.get(infra.id)
        if snapshot is None:
            unscanned.append(str(infra.id))
            continue
        inventory = Inventory.from_dict(snapshot.payload)
        accounts += 1
        simulated = simulated or inventory.simulated
        for section in inventory.sections:
            counts[section.category] = counts.get(section.category, 0) + len(section.items)
            managed += sum(1 for item in section.items if item.launchpad_managed)
        summary = findings_summary(build_findings(inventory))
        findings_total["total"] += summary["total"]
        findings_total["high"] += summary["by_severity"]["high"]
        findings_total["medium"] += summary["by_severity"]["medium"]
        findings_total["cost_leak_monthly_usd"] = round(findings_total["cost_leak_monthly_usd"] + summary["cost_leak_monthly_usd"], 2)
    return {
        "accounts_scanned": accounts,
        "accounts_unscanned": unscanned,
        "counts": counts,
        "launchpad_managed": managed,
        "existing": sum(counts.values()) - managed,
        "simulated": simulated,
        "findings": findings_total,
    }
