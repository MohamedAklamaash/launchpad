from api.cloud_providers.terraform_layout import Expr, TerraformLayout

_PRIVATE_SERVICES = Expr("module.network.private_services_connection")

LAYOUT = TerraformLayout(
    provider_id="gcp",
    required_providers={
        "google": ("hashicorp/google", ">= 6.0, < 7.0"),
        "random": ("hashicorp/random", ">= 3.6, < 4.0"),
    },
    backend_type="gcs",
    backend={"bucket": "{state_bucket}", "prefix": "infra/{infra_id}"},
    provider_name="google",
    provider={"project": "{scope}", "region": "{region}"},
    roles={"network": "vpc", "identity": "iam", "secrets": "secrets", "registry": "artifact_registry",
           "build": "cloud_build"},
    compute={"gke_autopilot": "gke_autopilot", "cloud_run": "cloud_run", "gce": "gce_docker"},
    databases={"postgres": "cloud_sql", "mysql": "cloud_sql", "redis": "memorystore"},
    protected_engines=("postgres", "mysql"),
    inputs={
        "postgres": {"private_services_connection": _PRIVATE_SERVICES, "storage_gb": Expr("{allocated_storage}")},
        "mysql": {"private_services_connection": _PRIVATE_SERVICES, "storage_gb": Expr("{allocated_storage}")},
        "redis": {"private_services_connection": _PRIVATE_SERVICES},
        "build": {
            "repository": Expr("module.registry.repository_id"),
            "builder_email": "{builder_email}",
            "source_bucket": "{build_bucket}",
        },
    },
)
