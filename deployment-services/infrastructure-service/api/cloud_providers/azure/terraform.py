from api.cloud_providers.terraform_layout import Block, Expr, TerraformLayout

_WORKLOAD_PRINCIPAL = Expr("module.identity.workload_principal_id")

LAYOUT = TerraformLayout(
    provider_id="azure",
    required_providers={
        "azurerm": ("hashicorp/azurerm", ">= 4.0, < 5.0"),
        "random": ("hashicorp/random", ">= 3.6, < 4.0"),
        "tls": ("hashicorp/tls", ">= 4.0, < 5.0"),
    },
    backend_type="azurerm",
    backend={
        "resource_group_name": "{scope}",
        "storage_account_name": "{state_account}",
        "container_name": "tfstate",
        "key": "infra/{infra_id}.tfstate",
        "use_azuread_auth": True,
    },
    provider_name="azurerm",
    provider={
        "subscription_id": "{subscription_id}",
        "tenant_id": "{tenant_id}",
        "resource_provider_registrations": "none",
        # Purging or recovering a soft-deleted vault is a subscription-scope action Launchpad's
        # resource-group role does not have: destroy leaves the vault soft-deleted (7 days).
        "features": Block(
            key_vault=Block(purge_soft_delete_on_destroy=False, recover_soft_deleted_key_vaults=False),
            # A soft-deleted workspace keeps its name for 14 days; delete it for good on destroy.
            log_analytics_workspace=Block(permanently_delete_on_destroy=True),
        ),
    },
    roles={"network": "vnet", "identity": "identity", "secrets": "keyvault", "registry": "acr", "build": "acr_tasks"},
    compute={"aks": "aks", "container_apps": "container_apps", "azure_vm": "vm_docker"},
    databases={"postgres": "postgres_flexible", "mysql": "mysql_flexible", "redis": "redis_cache"},
    inputs={
        "secrets": {"tenant_id": "{tenant_id}", "reader_principal_id": _WORKLOAD_PRINCIPAL},
        "registry": {"pull_principal_id": _WORKLOAD_PRINCIPAL},
        "postgres": {
            "subnet_id": Expr('module.network.database_subnet_ids["postgres"]'),
            "storage_gb": Expr("{allocated_storage}"),
        },
        "mysql": {
            "subnet_id": Expr('module.network.database_subnet_ids["mysql"]'),
            "storage_gb": Expr("{allocated_storage}"),
        },
        "redis": {"subnet_id": Expr('module.network.database_subnet_ids["redis"]')},
        "build": {"registry_id": Expr("module.registry.registry_id"), "registry_url": Expr("module.registry.registry_url")},
    },
)
