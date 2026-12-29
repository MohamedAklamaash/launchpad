from dataclasses import dataclass, field

KUBERNETES = "kubernetes"
CONTAINERS = "containers"
VM = "vm"

GA = "ga"
# Live and real-capable (the operator turns the real path on), but not yet verified on a real account.
BETA = "beta"
# Not usable for real yet: no real runtime (the "Docker host" VM kinds).
PREVIEW = "preview"
STATUS_LABELS = {GA: "GA", BETA: "Beta", PREVIEW: "Preview"}

AWS_REGIONS = [
    {"value": "us-east-1",      "label": "US East (N. Virginia)"},
    {"value": "us-east-2",      "label": "US East (Ohio)"},
    {"value": "us-west-1",      "label": "US West (N. California)"},
    {"value": "us-west-2",      "label": "US West (Oregon)"},
    {"value": "af-south-1",     "label": "Africa (Cape Town)"},
    {"value": "ap-east-1",      "label": "Asia Pacific (Hong Kong)"},
    {"value": "ap-south-1",     "label": "Asia Pacific (Mumbai)"},
    {"value": "ap-south-2",     "label": "Asia Pacific (Hyderabad)"},
    {"value": "ap-northeast-1", "label": "Asia Pacific (Tokyo)"},
    {"value": "ap-northeast-2", "label": "Asia Pacific (Seoul)"},
    {"value": "ap-northeast-3", "label": "Asia Pacific (Osaka)"},
    {"value": "ap-southeast-1", "label": "Asia Pacific (Singapore)"},
    {"value": "ap-southeast-2", "label": "Asia Pacific (Sydney)"},
    {"value": "ap-southeast-3", "label": "Asia Pacific (Jakarta)"},
    {"value": "ap-southeast-4", "label": "Asia Pacific (Melbourne)"},
    {"value": "ca-central-1",   "label": "Canada (Central)"},
    {"value": "ca-west-1",      "label": "Canada West (Calgary)"},
    {"value": "eu-central-1",   "label": "Europe (Frankfurt)"},
    {"value": "eu-central-2",   "label": "Europe (Zurich)"},
    {"value": "eu-west-1",      "label": "Europe (Ireland)"},
    {"value": "eu-west-2",      "label": "Europe (London)"},
    {"value": "eu-west-3",      "label": "Europe (Paris)"},
    {"value": "eu-north-1",     "label": "Europe (Stockholm)"},
    {"value": "eu-south-1",     "label": "Europe (Milan)"},
    {"value": "eu-south-2",     "label": "Europe (Spain)"},
    {"value": "il-central-1",   "label": "Israel (Tel Aviv)"},
    {"value": "me-central-1",   "label": "Middle East (UAE)"},
    {"value": "me-south-1",     "label": "Middle East (Bahrain)"},
    {"value": "sa-east-1",      "label": "South America (São Paulo)"},
]

# How the exit export describes one app on this compute type: an ECS task definition, the
# Kubernetes manifest the cluster target renders, or a provider-neutral container spec.
ECS_TASK_DEFINITION = "ecs_task_definition"
K8S_MANIFEST = "k8s_manifest"
CONTAINER_SPEC = "container_spec"


# What a managed (serverless) compute kind runs an app at when the caller gives no size. Fargate
# task definitions require a cpu/memory pair and pods want requests/limits, so the field stays; the
# customer is simply not asked. Existing apps and API callers that send values keep them.
MANAGED_DEFAULT_CPU = 0.25
MANAGED_DEFAULT_MEMORY = 0.5

MANAGED = "managed"
MACHINE = "machine"

# What an application is: a web service (URL, port, health), a long-running background worker (no port or
# URL), or a scheduled cron job. A compute lists the kinds it can run; background kinds are also gated by
# BACKGROUND_JOBS_ENABLED (docs/BACKGROUND_JOBS.md).
WEB = "web"
WORKER = "worker"
CRON = "cron"
APP_KINDS = (WEB, WORKER, CRON)
BACKGROUND_KINDS = (WORKER, CRON)


@dataclass(frozen=True)
class MachineSize:
    id: str
    vcpu: float
    memory_gb: float


@dataclass(frozen=True)
class Compute:
    id: str
    label: str
    kind: str
    export_format: str = ""
    status: str = GA
    # Machine types a VM target offers, smallest-sensible first; the first is the default.
    machine_sizes: tuple = ()
    app_kinds: tuple = (WEB,)

    @property
    def sizing(self):
        """"machine": the customer picks a machine type (VM kinds). "managed": the platform sizes it."""
        return MACHINE if self.kind == VM else MANAGED

    @property
    def app_export_format(self):
        if self.export_format:
            return self.export_format
        return K8S_MANIFEST if self.kind == KUBERNETES else CONTAINER_SPEC


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    status: str
    regions: list
    compute: tuple
    databases: tuple
    onboarding_script: str
    onboarding_shell: str
    default_compute: str
    metadata: dict = field(default_factory=dict)
    database_options: dict = field(default_factory=dict)
    # How the customer grants access, when there is more than one way. The adapter picks the default.
    trust_modes: tuple = ()
    # The managed build service that builds images inside the customer's own account
    # (application-service's api/builds registry maps it to an adapter). Empty: none.
    build_service: str = ""
    # How the tag/label contract (shared/tag_contract.py) is spelled on this cloud: "colon"
    # (launchpad:infra), "dash" (launchpad-infra: GCP label charset) or "k8s" (launchpad.dev/infra).
    tag_style: str = "colon"

    def compute_ids(self):
        return [c.id for c in self.compute]

    def region_ids(self):
        return [r["value"] for r in self.regions]

    def compute_label(self, compute_type):
        return next((c.label for c in self.compute if c.id == compute_type), compute_type)

    def kind_of(self, compute_type):
        return next((c.kind for c in self.compute if c.id == compute_type), None)


PROVIDERS = {
    "aws": Provider(
        id="aws", label="AWS", status=GA, regions=AWS_REGIONS,
        compute=(
            Compute("ecs_fargate", "ECS Fargate", CONTAINERS, export_format=ECS_TASK_DEFINITION, app_kinds=APP_KINDS),
            Compute("eks", "EKS (Kubernetes)", KUBERNETES, app_kinds=APP_KINDS),
            Compute(
                "ec2", "EC2 (Docker host)", VM, status=BETA, app_kinds=APP_KINDS,
                machine_sizes=(
                    MachineSize("t3.small", 2, 2), MachineSize("t3.medium", 2, 4),
                    MachineSize("t3.large", 2, 8), MachineSize("t3.xlarge", 4, 16),
                ),
            ),
        ),
        databases=(
            ("postgres", "PostgreSQL (Amazon RDS)"),
            ("mysql", "MySQL (Amazon RDS)"),
            ("redis", "Redis (ElastiCache)"),
            ("docdb", "MongoDB (DocumentDB)"),
        ),
        onboarding_script="create_aws_role.sh", onboarding_shell="bash",
        default_compute="ecs_fargate", build_service="codebuild",
        trust_modes=("external_id", "web_identity"),
    ),
    "gcp": Provider(
        id="gcp", label="Google Cloud", status=BETA,
        regions=[
            {"value": "us-central1", "label": "Iowa (us-central1)"},
            {"value": "europe-west1", "label": "Belgium (europe-west1)"},
            {"value": "asia-south1", "label": "Mumbai (asia-south1)"},
        ],
        compute=(
            Compute("gke_autopilot", "GKE Autopilot (Kubernetes)", KUBERNETES),
            Compute("cloud_run", "Cloud Run", CONTAINERS),
            Compute(
                "gce", "Compute Engine (Docker host)", VM, status=PREVIEW,
                machine_sizes=(
                    MachineSize("e2-small", 2, 2), MachineSize("e2-medium", 2, 4),
                    MachineSize("e2-standard-2", 2, 8), MachineSize("e2-standard-4", 4, 16),
                ),
            ),
        ),
        databases=(
            ("postgres", "Cloud SQL for PostgreSQL"),
            ("mysql", "Cloud SQL for MySQL"),
            ("redis", "Memorystore for Redis"),
        ),
        onboarding_script="create_gcp_service_account.sh", onboarding_shell="cloud-shell", default_compute="cloud_run",
        build_service="cloud_build", tag_style="dash",
        database_options={
            "postgres": {"versions": ("16", "15"), "instance_classes": ("db-f1-micro", "db-g1-small", "db-custom-1-3840")},
            "mysql": {"versions": ("8.0",), "instance_classes": ("db-f1-micro", "db-g1-small", "db-custom-1-3840")},
            "redis": {"versions": ("7.2",), "instance_classes": ("BASIC_M1", "STANDARD_M1")},
        },
    ),
    "azure": Provider(
        id="azure", label="Azure", status=BETA,
        regions=[
            {"value": "eastus", "label": "East US (eastus)"},
            {"value": "westeurope", "label": "West Europe (westeurope)"},
            {"value": "centralindia", "label": "Central India (centralindia)"},
        ],
        compute=(
            Compute("aks", "AKS (Kubernetes)", KUBERNETES),
            Compute("container_apps", "Azure Container Apps", CONTAINERS),
            Compute(
                "azure_vm", "Azure VM (Docker host)", VM, status=PREVIEW,
                machine_sizes=(
                    MachineSize("Standard_B1ms", 1, 2), MachineSize("Standard_B2s", 2, 4),
                    MachineSize("Standard_B2ms", 2, 8), MachineSize("Standard_B4ms", 4, 16),
                ),
            ),
        ),
        databases=(
            ("postgres", "Azure Database for PostgreSQL"),
            ("mysql", "Azure Database for MySQL"),
            ("redis", "Azure Cache for Redis"),
        ),
        onboarding_script="create_azure_service_principal.sh", onboarding_shell="cloud-shell", default_compute="container_apps",
        build_service="acr_tasks", tag_style="dash",
        trust_modes=("web_identity", "consent", "client_secret"),
        database_options={
            "postgres": {"versions": ("16", "15"), "instance_classes": ("B_Standard_B1ms", "GP_Standard_D2s_v3")},
            "mysql": {"versions": ("8.0.21",), "instance_classes": ("B_Standard_B1ms", "GP_Standard_D2s_v3")},
            "redis": {"versions": ("6",), "instance_classes": ("C0", "C1")},
        },
    ),
    "byo": Provider(
        # GA since 2026-12-29: agent mode proven on a real cluster (connect, in-cluster build, deploy, URL,
        # logs, redeploy, rollback, delete, Delete everything, verifier certificate); direct mode on kind in CI.
        # Real clusters stay operator opt-in (`byo` in REAL_PROVISIONING_PROVIDERS): ByoKubernetesAdapter.
        id="byo", label="Your Kubernetes cluster", status=GA, regions=[],
        compute=(Compute("byo_k8s", "Kubernetes (your cluster)", KUBERNETES, app_kinds=APP_KINDS),),
        databases=(),
        onboarding_script="create_k8s_service_account.sh", onboarding_shell="bash",
        default_compute="byo_k8s", tag_style="k8s", build_service="in_cluster_buildkit",
    ),
}

PROVIDER_IDS = tuple(PROVIDERS)
DEFAULT_PROVIDER = "aws"


def get_provider(provider_id):
    return PROVIDERS.get(str(provider_id or "").lower())


def provider_of_compute(compute_type):
    return next((p for p in PROVIDERS.values() if compute_type in p.compute_ids()), None)


def compute_kind(compute_type):
    provider = provider_of_compute(compute_type)
    return provider.kind_of(compute_type) if provider else None


def app_export_format(compute_type):
    provider = provider_of_compute(compute_type)
    compute = next((c for c in provider.compute if c.id == compute_type), None) if provider else None
    return compute.app_export_format if compute else CONTAINER_SPEC


def is_kubernetes(compute_type):
    return compute_kind(compute_type) == KUBERNETES


def is_vm(compute_type):
    return compute_kind(compute_type) == VM


def _compute(compute_type):
    provider = provider_of_compute(compute_type)
    return next((c for c in provider.compute if c.id == compute_type), None) if provider else None


def compute_sizing(compute_type):
    """MACHINE when the customer picks a machine type for this compute, else MANAGED."""
    compute = _compute(compute_type)
    return compute.sizing if compute else MANAGED


def machine_sizes(compute_type):
    compute = _compute(compute_type)
    return compute.machine_sizes if compute else ()


def machine_size(compute_type, size_id):
    """The catalog entry for a machine type of this compute, or None."""
    return next((m for m in machine_sizes(compute_type) if m.id == size_id), None)


def default_machine_size(compute_type):
    sizes = machine_sizes(compute_type)
    return sizes[0] if sizes else None


def app_kinds(compute_type):
    """The kinds this compute can run, whether or not background jobs are switched on."""
    compute = _compute(compute_type)
    return compute.app_kinds if compute else (WEB,)


def status_of(compute_type):
    """The status that applies to one compute target: its own when it is Preview or Beta, else its provider's."""
    provider = provider_of_compute(compute_type)
    if provider is None:
        return None
    compute = next(c for c in provider.compute if c.id == compute_type)
    return compute.status if compute.status in (PREVIEW, BETA) else provider.status


def database_engines(provider_id):
    provider = get_provider(provider_id)
    return [engine for engine, _ in provider.databases] if provider else []


def capabilities(*, available, compute_enabled, database_options=None, default_trust_mode=None, discovers=None,
                 databases_enabled=None, background_jobs_enabled=False):
    return [
        {
            "id": p.id,
            "label": p.label,
            "status": p.status,
            "available": bool(available(p.id)),
            "regions": [dict(r) for r in p.regions],
            "compute": [
                {
                    "id": c.id, "label": c.label, "kind": c.kind, "status": c.status,
                    "enabled": bool(compute_enabled(c.id)), "baseline_cost": _baseline_cost(p.id, c.id),
                    "sizing": c.sizing,
                    "app_kinds": list(c.app_kinds if background_jobs_enabled else (WEB,)),
                    **_databases_flag(databases_enabled, c.id),
                    "machine_sizes": [
                        {"id": m.id, "vcpu": m.vcpu, "memory_gb": m.memory_gb} for m in c.machine_sizes
                    ],
                    "default_size": (
                        None if c.machine_sizes
                        else {"vcpu": MANAGED_DEFAULT_CPU, "memory_gb": MANAGED_DEFAULT_MEMORY}
                    ),
                }
                for c in p.compute
            ],
            "databases": [
                _database_entry(p.id, engine, label, database_options) for engine, label in p.databases
            ],
            "default_compute": p.default_compute,
            # Read-only inventory of what already exists in a connected account (docs/DISCOVERY.md).
            "discovery": bool(discovers(p.id)) if discovers else False,
            "onboarding": {
                "script": p.onboarding_script,
                "shell": p.onboarding_shell,
                "trust_modes": list(p.trust_modes),
                "default_trust_mode": default_trust_mode(p.id) if default_trust_mode else None,
            },
        }
        for p in PROVIDERS.values()
    ]


def _databases_flag(databases_enabled, compute_type):
    value = databases_enabled(compute_type) if databases_enabled else None
    return {} if value is None else {"databases": bool(value)}


def _baseline_cost(provider_id, compute_type):
    from shared.cloud_prices import baseline_estimate

    return baseline_estimate(provider_id, compute_type)


def _database_entry(provider_id, engine, label, database_options):
    from shared.cloud_prices import database_prices

    entry = {"engine": engine, "label": label, "usd_per_day": database_prices(provider_id, engine)}
    options = database_options(provider_id, engine) if database_options else None
    if options is not None:
        versions, classes = options
        entry["versions"] = list(versions)
        entry["instance_classes"] = list(classes)
    return entry
