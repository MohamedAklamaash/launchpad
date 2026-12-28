"""Read-only discovery of what already exists in a connected account.

One DiscoveryPort per provider turns the account's own list/describe calls into this
normalized inventory, so the dashboard can show a customer's existing networks, compute,
clusters, databases, load balancers, storage, registries, DNS, CDN and observability resources
without a provider branch anywhere else.

Rules every port follows:
- read-only: list/describe/get only, with the actions it needs declared in required_actions();
- no secrets: no credential, kubeconfig, connection string or environment variable is read or
  returned (InventoryItem refuses attribute keys that look like one);
- bounded: scope.regions is the only set of regions scanned, and the port stops at
  scope.deadline() and scope.max_items_per_section;
- "no access" is data, not an exception: a SectionAccess row per service and region says what
  could not be read and which actions would allow it.
"""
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
# The four sections every port had before networks and the rest; a port that only knows these
# gets the others reported as `unsupported` (data, not an error) by the service.
CORE_CATEGORIES = (KUBERNETES, CONTAINERS, DATABASES, LOAD_BALANCERS)

# Provider-neutral section titles; a port can override the wording per provider
# (AWS: "Containers (ECS)", GCP: "Containers (Cloud Run)").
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

# Region of a resource that has none (S3 buckets, hosted zones, CloudFront, IAM).
GLOBAL = "global"

# Relationship keys an item may carry in `relations` (ids of other inventory rows), so the
# dashboard can draw network -> subnet -> workload without knowing the provider.
REL_NETWORK = "network"
REL_SUBNET = "subnet"
REL_FIREWALL = "firewall"
REL_PARENT = "parent"
RELATION_KEYS = (REL_NETWORK, REL_SUBNET, REL_FIREWALL, REL_PARENT)

# SRE signals a port may raise on a row. The id is the contract; wording, severity and the
# finding group live in findings.py so every provider's rows produce the same Findings tab.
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
# Listed, but the describe call that fills in status/version/counts was refused.
ITEM_ACCESS_LIMITED = "limited"

_SECRET_KEY = re.compile(r"secret|token|password|passwd|kubeconfig|credential|private|env", re.IGNORECASE)
# Tag keys are the customer's own words; one that looks like a secret is dropped, not an error.
_SECRET_TAG = re.compile(r"secret|token|password|passwd|credential", re.IGNORECASE)
MAX_TAGS = 50
MAX_TAG_LENGTH = 256


def clean_tags(raw) -> dict:
    """The resource's own tags (AWS Key/Value lists or plain dicts) for display: secret-looking
    keys dropped, values stringified and capped, at most MAX_TAGS. `aws:`-style system tags stay."""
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
    """This provider (or this infrastructure) cannot be inventoried."""


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class DiscoveryScope:
    """What one discovery run may touch. regions is the full set scanned: the infrastructure's
    own region by default, plus the ones the user picked; never a provider's whole region list."""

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
    """One existing resource. `kind` is the provider's own resource kind, spelled like the
    teardown catalog does ("eks:cluster", "ecs:cluster", "rds:db", "gke:cluster",
    "k8s:namespace"), so costs and labels can be shared with it."""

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
    # Display-only integers: {"nodes": 3, "services": 2, "tasks": 5, "node_groups": 1}.
    counts: dict = field(default_factory=dict)
    # Display-only strings: engine, instance_class, scheme, lb_type, mode, location, cidr, zone.
    attributes: dict = field(default_factory=dict)
    est_monthly_usd: float | None = None
    cost_note: str | None = None
    access: str = ITEM_ACCESS_FULL
    # The resource's own tags, cleaned by clean_tags(); what the drawer shows under Tags.
    tags: dict = field(default_factory=dict)
    # {RELATION_KEY: (ids of other rows,)}: network, subnet, firewall, parent. Drives the topology view.
    relations: dict = field(default_factory=dict)
    # Structured, display-only JSON (lists of dicts of strings/ints): firewall rules, routes,
    # listeners, target health, subnets' free addresses. Keys obey the same no-secret rule.
    details: dict = field(default_factory=dict)
    # SRE signals from FLAGS; findings.py turns them into the Findings tab.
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
    """How one service read went in one region. `actions` are the provider actions that read
    would need (what the dashboard shows under "Launchpad needs read access to ...")."""

    category: str
    status: str
    region: str | None = None
    actions: tuple = ()
    message: str | None = None
    # The provider service inside the section this row is about ("ec2", "autoscaling"), when a
    # section is fed by more than one and only some could be read.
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
    # True when the port stopped at scope.max_items_per_section.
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
    # Demo deployments: realistic rows, nothing read from a cloud account.
    simulated: bool = False
    # Some section or region could not be read in full (denied, error or timeout).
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
    """A section this provider has no service for: a definitive answer, shown as such."""
    where = f" on {provider_label}" if provider_label else ""
    return Section(category=category, label=label, access=(SectionAccess(
        category=category, status=ACCESS_UNSUPPORTED,
        message=f"Launchpad does not list {label.lower()}{where} yet.",
    ),))


def with_unsupported(inventory: Inventory, categories, labels=None, *, provider_label=None) -> Inventory:
    """The inventory with an `unsupported` section for every requested category the port did not
    produce, in CATEGORIES order. The service calls this so a port that only knows the core four
    never has to."""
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
    """Assemble sections (any order, missing ones become empty) into one Inventory, marking it
    partial when any read was not ok."""
    labels = {**DEFAULT_SECTION_LABELS, **(labels or {})}
    by_category = {s.category: s for s in sections}
    ordered = tuple(by_category.get(c) or Section(category=c, label=labels[c]) for c in scope.categories)
    # unsupported is a definitive answer (this provider has no such service), not a failed read.
    partial = (
        any(a.status not in (ACCESS_OK, ACCESS_UNSUPPORTED) for s in ordered for a in s.access)
        or any(s.truncated for s in ordered)
    )
    return Inventory(
        provider=provider, account_id=str(account_id), regions_scanned=scope.regions, sections=ordered,
        simulated=simulated, partial=partial,
    )


class DiscoveryPort:
    """What a provider implements. The service authenticates (adapter.discovery_credentials) and
    passes the provider-neutral credentials dict in; the port never stores or logs it."""

    provider_id: str | None = None

    def section_labels(self) -> dict:
        return dict(DEFAULT_SECTION_LABELS)

    def supported_categories(self) -> tuple:
        """The categories this port can read, in CATEGORIES order. Default: the ones it labels
        (ports written before networks and the rest label only the core four)."""
        labelled = set(self.section_labels())
        return tuple(c for c in CATEGORIES if c in labelled)

    def required_actions(self) -> tuple:
        """Every read action the port can issue, for the policy data and the dashboard's
        "what Launchpad reads" list."""
        return ()

    def actions_for(self, category) -> tuple:
        """The subset of required_actions() one section needs; shown beside a denied section."""
        return self.required_actions()

    def discover(self, infra, credentials: dict, scope: DiscoveryScope) -> Inventory:
        raise DiscoveryUnavailable(f"{self.provider_id} does not support discovery yet")

    def demo_inventory(self, infra, scope: DiscoveryScope) -> Inventory:
        """Demo deployments: a realistic, clearly simulated inventory derived from hashes of the
        full infrastructure id (never a UUID prefix). Default: nothing."""
        return empty_inventory(self.provider_id, infra.code, scope, labels=self.section_labels(), simulated=True)
