# Customer-account Terraform: Azure (Preview)

**Status: never applied.** Launchpad has no Azure subscription to run these against. They
pass `terraform fmt` and `terraform validate` in CI (job `check-terraform`) and nothing more.
Azure in the dashboard is Preview and runs on the demo simulation; see *What real validation
needs* below before treating any of this as working.

## Module interface

Same vocabulary as `../gcp/README.md`:

| Role | Azure module | Outputs |
|---|---|---|
| network | `vnet` | `network_id`, `subnet_id`, `database_subnet_ids` (per engine) |
| identity | `identity` | `workload_identity`, `workload_principal_id`, `workload_client_id` |
| secrets | `keyvault` | `secret_store_id` |
| registry | `acr` | `registry_url` |
| compute (kubernetes) | `aks` | `cluster_id`, `endpoint` (FQDN of the ingress static IP) |
| compute (containers) | `container_apps` | `cluster_id`, `endpoint` (environment default domain) |
| database postgres | `postgres_flexible` | `endpoint`, `port`, `secret_ref` |
| database mysql | `mysql_flexible` | same |
| database redis | `redis_cache` | same |

`scope` is the resource group `create_azure_service_principal.sh` scoped the service
principal to. Every module reads it with a data source and never creates a resource group:
the principal cannot. Nothing is created at subscription level.

## What real validation needs

1. An Azure subscription and a run of the onboarding script (it creates the resource group,
   the custom role and the service principal whose sealed secret the worker uses).
2. Grants missing from `api/cloud_providers/azure/policy.json` v1:
   - Key Vault (`Microsoft.KeyVault/vaults/*` plus secret set): `keyvault` and the database
     modules store connection secrets there. v1 deliberately grants no Key Vault.
   - `Microsoft.Authorization/roleAssignments/write`, narrowly: `acr` grants AcrPull to the
     workload identity, and the AKS cluster identity needs Network Contributor on the
     resource group to bind the `aks` ingress static IP. v1 has no Authorization action, by
     design; the alternative is the script making those two assignments itself.
   - A Terraform state backend (storage account + blob container in the resource group).
   Each is a `version` bump and a `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump.
3. Unconfirmed (needs a real run): whether AKS creates its node resource group with an
   RG-scoped principal, and the Container Apps subnet size (the module uses a /23).
4. A first `apply` per compute type with and without each database engine, then `destroy`.
