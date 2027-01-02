from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

NETWORKS = "networks"
COMPUTE = "compute"
KUBERNETES = "kubernetes"
CONTAINERS = "containers"
DATABASES = "databases"
LOAD_BALANCERS = "load_balancers"
STORAGE = "storage"
REGISTRIES = "registries"
DNS = "dns"
CDN = "cdn"
IDENTITY = "identity"
OBSERVABILITY = "observability"
CATEGORIES = (
    NETWORKS, COMPUTE, KUBERNETES, CONTAINERS, DATABASES, LOAD_BALANCERS,
    STORAGE, REGISTRIES, DNS, CDN, IDENTITY, OBSERVABILITY,
)
CORE_CATEGORIES = (KUBERNETES, CONTAINERS, DATABASES, LOAD_BALANCERS)

DEFAULT_SECTION_LABELS = {
    NETWORKS: "Networks",
    COMPUTE: "Compute",
    KUBERNETES: "Kubernetes clusters",
    CONTAINERS: "Containers",
    DATABASES: "Databases",
    LOAD_BALANCERS: "Load balancers",
    STORAGE: "Storage",
    REGISTRIES: "Registries",
    DNS: "DNS",
    CDN: "CDN",
    IDENTITY: "Identity",
    OBSERVABILITY: "Observability",
}

GLOBAL = "global"

REL_NETWORK = "network"
REL_SUBNET = "subnet"
REL_FIREWALL = "firewall"
REL_PARENT = "parent"
RELATION_KEYS = (REL_NETWORK, REL_SUBNET, REL_FIREWALL, REL_PARENT)

FLAG_PUBLIC_SUBNET = "public_subnet"
FLAG_OPEN_TO_WORLD = "open_to_world"
FLAG_OPEN_WEB = "open_web"
FLAG_PUBLIC_DATABASE = "public_database"
FLAG_PUBLIC_BUCKET = "public_bucket"
FLAG_PUBLIC_INSTANCE = "public_instance"
FLAG_INTERNET_FACING = "internet_facing"
FLAG_IDLE_NAT = "idle_nat"
FLAG_UNATTACHED_IP = "unattached_ip"
FLAG_UNATTACHED_VOLUME = "unattached_volume"
FLAG_NO_HEALTHY_TARGETS = "no_healthy_targets"
FLAG_STOPPED_WITH_VOLUMES = "stopped_with_volumes"
FLAG_UNTAGGED = "untagged"
FLAG_UNENCRYPTED = "unencrypted"
FLAG_NO_FLOW_LOGS = "no_flow_logs"
FLAG_NO_BACKUPS = "no_backups"
FLAG_SINGLE_AZ = "single_az"
FLAG_NO_VERSIONING = "no_versioning"
FLAG_NO_RETENTION = "no_retention"
FLAG_EOL_VERSION = "eol_version"
FLAG_EOL_SOON = "eol_soon"
FLAGS = (
    FLAG_PUBLIC_SUBNET, FLAG_OPEN_TO_WORLD, FLAG_OPEN_WEB, FLAG_PUBLIC_DATABASE, FLAG_PUBLIC_BUCKET,
    FLAG_PUBLIC_INSTANCE, FLAG_INTERNET_FACING, FLAG_IDLE_NAT, FLAG_UNATTACHED_IP, FLAG_UNATTACHED_VOLUME,
    FLAG_NO_HEALTHY_TARGETS, FLAG_STOPPED_WITH_VOLUMES, FLAG_UNTAGGED, FLAG_UNENCRYPTED, FLAG_NO_FLOW_LOGS,
    FLAG_NO_BACKUPS, FLAG_SINGLE_AZ, FLAG_NO_VERSIONING, FLAG_NO_RETENTION, FLAG_EOL_VERSION, FLAG_EOL_SOON,
)

ACCESS_OK = "ok"
ACCESS_DENIED = "denied"
ACCESS_ERROR = "error"
ACCESS_TIMEOUT = "timeout"
ACCESS_UNSUPPORTED = "unsupported"
ACCESS_STATES = (ACCESS_OK, ACCESS_DENIED, ACCESS_ERROR, ACCESS_TIMEOUT, ACCESS_UNSUPPORTED)

ITEM_ACCESS_FULL = "full"
ITEM_ACCESS_LIMITED = "limited"

_SECRET_KEY = re.compile(r"secret|token|password|passwd|kubeconfig|credential|private|env", re.IGNORECASE)
_SECRET_TAG = re.compile(r"secret|token|password|passwd|credential", re.IGNORECASE)
MAX_TAGS = 50
MAX_TAG_LENGTH = 256


def clean_tags(raw) -> dict:
    if isinstance(raw, dict):
        pairs = list(raw.items())
    else:
        pairs = [(t.get("Key", t.get("key")), t.get("Value", t.get("value"))) for t in (raw or []) if isinstance(t, dict)]
    tags = {}
    for key, value in pairs:
        key = str(key or "")
        if not key or _SECRET_TAG.search(key):
            continue
        tags[key[:MAX_TAG_LENGTH]] = str("" if value is None else value)[:MAX_TAG_LENGTH]
        if len(tags) >= MAX_TAGS:
            break
    return tags


class DiscoveryUnavailable(Exception):
    pass


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class DiscoveryScope:

    regions: tuple = ()
    categories: tuple = CATEGORIES
    timeout_seconds: float = 20.0
    max_items_per_section: int = 200
    started_at: float = field(default_factory=time.monotonic)

    def __post_init__(self):
        object.__setattr__(self, "regions", tuple(self.regions))
        object.__setattr__(self, "categories", tuple(self.categories))
        unknown = set(self.categories) - set(CATEGORIES)
        if unknown:
            raise ValueError(f"unknown inventory categories: {sorted(unknown)}")

    def remaining_seconds(self) -> float:
        return max(0.0, self.timeout_seconds - (time.monotonic() - self.started_at))

    def expired(self) -> bool:
        return self.remaining_seconds() <= 0


@dataclass(frozen=True)
class InventoryItem:

    id: str
    kind: str
    category: str
    name: str
    region: str | None = None
    status: str | None = None
    version: str | None = None
    created_at: str | None = None
    launchpad_managed: bool = False
    launchpad_infra_id: str | None = None
    console_url: str | None = None
    counts: dict = field(default_factory=dict)
    attributes: dict = field(default_factory=dict)
    est_monthly_usd: float | None = None
    cost_note: str | None = None
    access: str = ITEM_ACCESS_FULL
    tags: dict = field(default_factory=dict)
    relations: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)
    flags: tuple = ()

    def __post_init__(self):
        if self.category not in CATEGORIES:
            raise ValueError(f"unknown inventory category {self.category!r}")
        if self.access not in (ITEM_ACCESS_FULL, ITEM_ACCESS_LIMITED):
            raise ValueError(f"unknown item access {self.access!r}")
        for key, value in self.counts.items():
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"count {key!r} must be an int")
        for key, value in self.attributes.items():
            if _SECRET_KEY.search(str(key)):
                raise ValueError(f"attribute {key!r} looks like a secret; discovery never carries one")
            if not isinstance(value, str):
                raise TypeError(f"attribute {key!r} must be a string")
        for key in self.details:
            if _SECRET_KEY.search(str(key)):
                raise ValueError(f"detail {key!r} looks like a secret; discovery never carries one")
        unknown = set(self.relations) - set(RELATION_KEYS)
        if unknown:
            raise ValueError(f"unknown relation keys {sorted(unknown)}")
        object.__setattr__(self, "relations", {k: tuple(str(v) for v in vs) for k, vs in self.relations.items()})
        object.__setattr__(self, "flags", tuple(self.flags))
        unknown_flags = set(self.flags) - set(FLAGS)
        if unknown_flags:
            raise ValueError(f"unknown flags {sorted(unknown_flags)}")
        for key in self.tags:
            if _SECRET_TAG.search(str(key)):
                raise ValueError(f"tag {key!r} looks like a secret; pass tags through clean_tags()")

    @property
    def est_daily_usd(self) -> float | None:
        return None if self.est_monthly_usd is None else round(self.est_monthly_usd / 30, 2)


@dataclass(frozen=True)
class SectionAccess:

    category: str
    status: str
    region: str | None = None
    actions: tuple = ()
    message: str | None = None
    service: str | None = None

    def __post_init__(self):
        if self.category not in CATEGORIES:
            raise ValueError(f"unknown inventory category {self.category!r}")
        if self.status not in ACCESS_STATES:
            raise ValueError(f"unknown access status {self.status!r}")
        object.__setattr__(self, "actions", tuple(self.actions))


@dataclass(frozen=True)
class Section:
    category: str
    label: str
    items: tuple = ()
    access: tuple = ()
    truncated: bool = False

    def __post_init__(self):
        if self.category not in CATEGORIES:
            raise ValueError(f"unknown inventory category {self.category!r}")
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "access", tuple(self.access))
        for item in self.items:
            if item.category != self.category:
                raise ValueError(f"item {item.id!r} is {item.category}, not {self.category}")

    @property
    def denied(self) -> bool:
        return any(a.status == ACCESS_DENIED for a in self.access)

    @property
    def unsupported(self) -> bool:
        return bool(self.access) and all(a.status == ACCESS_UNSUPPORTED for a in self.access)


@dataclass(frozen=True)
class Inventory:
    provider: str
    account_id: str
    regions_scanned: tuple
    sections: tuple
    fetched_at: str = field(default_factory=utc_now_iso)
    simulated: bool = False
    partial: bool = False

    def __post_init__(self):
        object.__setattr__(self, "regions_scanned", tuple(self.regions_scanned))
        object.__setattr__(self, "sections", tuple(self.sections))
        seen = [s.category for s in self.sections]
        if len(seen) != len(set(seen)):
            raise ValueError("one Section per category")

    def section(self, category) -> Section | None:
        return next((s for s in self.sections if s.category == category), None)

    def summary(self) -> dict:
        return {s.category: len(s.items) for s in self.sections}

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Inventory:
        sections = []
        for raw in data.get("sections", []):
            sections.append(Section(
                category=raw["category"], label=raw["label"], truncated=bool(raw.get("truncated", False)),
                items=tuple(InventoryItem(**item) for item in raw.get("items", [])),
                access=tuple(SectionAccess(**access) for access in raw.get("access", [])),
            ))
        return cls(
            provider=data["provider"], account_id=data["account_id"],
            regions_scanned=tuple(data.get("regions_scanned", ())), sections=tuple(sections),
            fetched_at=data["fetched_at"], simulated=bool(data.get("simulated", False)),
            partial=bool(data.get("partial", False)),
        )


def unsupported_section(category, label, *, provider_label=None) -> Section:
    where = f" on {provider_label}" if provider_label else ""
    return Section(category=category, label=label, access=(SectionAccess(
        category=category, status=ACCESS_UNSUPPORTED,
        message=f"Launchpad does not list {label.lower()}{where} yet.",
    ),))


def with_unsupported(inventory: Inventory, categories, labels=None, *, provider_label=None) -> Inventory:
    labels = {**DEFAULT_SECTION_LABELS, **(labels or {})}
    present = {s.category: s for s in inventory.sections}
    ordered = tuple(
        present.get(c) or unsupported_section(c, labels[c], provider_label=provider_label)
        for c in CATEGORIES if c in categories or c in present
    )
    return Inventory(
        provider=inventory.provider, account_id=inventory.account_id, regions_scanned=inventory.regions_scanned,
        sections=ordered, fetched_at=inventory.fetched_at, simulated=inventory.simulated, partial=inventory.partial,
    )


def empty_inventory(provider, account_id, scope: DiscoveryScope, *, labels=None, simulated=False) -> Inventory:
    labels = {**DEFAULT_SECTION_LABELS, **(labels or {})}
    return Inventory(
        provider=provider, account_id=str(account_id), regions_scanned=scope.regions,
        sections=tuple(Section(category=c, label=labels[c]) for c in scope.categories), simulated=simulated,
    )


def build_inventory(provider, account_id, scope: DiscoveryScope, sections, *, labels=None, simulated=False) -> Inventory:
    labels = {**DEFAULT_SECTION_LABELS, **(labels or {})}
    by_category = {s.category: s for s in sections}
    ordered = tuple(by_category.get(c) or Section(category=c, label=labels[c]) for c in scope.categories)
    partial = (
        any(a.status not in (ACCESS_OK, ACCESS_UNSUPPORTED) for s in ordered for a in s.access)
        or any(s.truncated for s in ordered)
    )
    return Inventory(
        provider=provider, account_id=str(account_id), regions_scanned=scope.regions, sections=ordered,
        simulated=simulated, partial=partial,
    )


class DiscoveryPort:

    provider_id: str | None = None

    def section_labels(self) -> dict:
        return dict(DEFAULT_SECTION_LABELS)

    def supported_categories(self) -> tuple:
        labelled = set(self.section_labels())
        return tuple(c for c in CATEGORIES if c in labelled)

    def required_actions(self) -> tuple:
        return ()

    def actions_for(self, category) -> tuple:
        return self.required_actions()

    def discover(self, infra, credentials: dict, scope: DiscoveryScope) -> Inventory:
        raise DiscoveryUnavailable(f"{self.provider_id} does not support discovery yet")

    def demo_inventory(self, infra, scope: DiscoveryScope) -> Inventory:
        return empty_inventory(self.provider_id, infra.code, scope, labels=self.section_labels(), simulated=True)
