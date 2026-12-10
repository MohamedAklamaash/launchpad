import re
import uuid
from dataclasses import dataclass, field

KUBERNETES = "kubernetes"
CONTAINERS = "containers"

GA = "ga"
PREVIEW = "preview"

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

_GCP_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


@dataclass(frozen=True)
class Compute:
    id: str
    label: str
    kind: str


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
    code_label: str
    identity_fields: tuple
    binding_field: str
    default_compute: str
    metadata: dict = field(default_factory=dict)

    def compute_ids(self):
        return [c.id for c in self.compute]

    def region_ids(self):
        return [r["value"] for r in self.regions]

    def kind_of(self, compute_type):
        return next((c.kind for c in self.compute if c.id == compute_type), None)

    def normalize_code(self, raw):
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"{self.code_label} is required in the 'code' field for {self.label} infrastructure.")
        value = raw.strip()
        if self.id == "gcp":
            value = value.lower()
            if not _GCP_PROJECT_ID.fullmatch(value):
                raise ValueError(
                    "GCP project ID must be 6-30 characters: lowercase letters, digits and hyphens, "
                    "starting with a letter."
                )
            return value
        if self.id == "azure":
            try:
                return str(uuid.UUID(value))
            except ValueError:
                raise ValueError("Azure subscription ID must be a UUID.") from None
        return value


PROVIDERS = {
    "aws": Provider(
        id="aws", label="AWS", status=GA, regions=AWS_REGIONS,
        compute=(
            Compute("ecs_fargate", "ECS Fargate", CONTAINERS),
            Compute("eks", "EKS (Kubernetes)", KUBERNETES),
        ),
        databases=(
            ("postgres", "PostgreSQL (Amazon RDS)"),
            ("mysql", "MySQL (Amazon RDS)"),
            ("redis", "Redis (ElastiCache)"),
            ("docdb", "MongoDB (DocumentDB)"),
        ),
        onboarding_script="create_aws_role.sh", onboarding_shell="bash",
        code_label="AWS Account ID", identity_fields=("account_id",), binding_field="account_id",
        default_compute="ecs_fargate",
    ),
    "gcp": Provider(
        id="gcp", label="Google Cloud", status=PREVIEW,
        regions=[
            {"value": "us-central1", "label": "Iowa (us-central1)"},
            {"value": "europe-west1", "label": "Belgium (europe-west1)"},
            {"value": "asia-south1", "label": "Mumbai (asia-south1)"},
        ],
        compute=(
            Compute("gke_autopilot", "GKE Autopilot (Kubernetes)", KUBERNETES),
            Compute("cloud_run", "Cloud Run", CONTAINERS),
        ),
        databases=(
            ("postgres", "Cloud SQL for PostgreSQL"),
            ("mysql", "Cloud SQL for MySQL"),
            ("redis", "Memorystore for Redis"),
        ),
        onboarding_script="create_gcp_service_account.sh", onboarding_shell="cloud-shell",
        code_label="GCP project ID", identity_fields=("project_id", "service_account_email"),
        binding_field="project_id", default_compute="cloud_run",
    ),
    "azure": Provider(
        id="azure", label="Azure", status=PREVIEW,
        regions=[
            {"value": "eastus", "label": "East US (eastus)"},
            {"value": "westeurope", "label": "West Europe (westeurope)"},
            {"value": "centralindia", "label": "Central India (centralindia)"},
        ],
        compute=(
            Compute("aks", "AKS (Kubernetes)", KUBERNETES),
            Compute("container_apps", "Azure Container Apps", CONTAINERS),
        ),
        databases=(
            ("postgres", "Azure Database for PostgreSQL"),
            ("mysql", "Azure Database for MySQL"),
            ("redis", "Azure Cache for Redis"),
        ),
        onboarding_script="create_azure_service_principal.sh", onboarding_shell="cloud-shell",
        code_label="Azure subscription ID", identity_fields=("tenant_id", "subscription_id", "client_id"),
        binding_field="subscription_id", default_compute="container_apps",
    ),
}

PROVIDER_IDS = tuple(PROVIDERS)


def get_provider(provider_id):
    return PROVIDERS.get(str(provider_id or "").lower())


def provider_of_compute(compute_type):
    return next((p for p in PROVIDERS.values() if compute_type in p.compute_ids()), None)


def compute_kind(compute_type):
    provider = provider_of_compute(compute_type)
    return provider.kind_of(compute_type) if provider else None


def is_kubernetes(compute_type):
    return compute_kind(compute_type) == KUBERNETES


def database_engines(provider_id):
    provider = get_provider(provider_id)
    return [engine for engine, _ in provider.databases] if provider else []


def capabilities(*, available, compute_enabled):
    return [
        {
            "id": p.id,
            "label": p.label,
            "status": p.status,
            "available": bool(available(p.id)),
            "regions": [dict(r) for r in p.regions],
            "compute": [
                {"id": c.id, "label": c.label, "kind": c.kind, "enabled": bool(compute_enabled(c.id))}
                for c in p.compute
            ],
            "databases": [{"engine": engine, "label": label} for engine, label in p.databases],
            "onboarding": {"script": p.onboarding_script, "shell": p.onboarding_shell},
        }
        for p in PROVIDERS.values()
    ]
