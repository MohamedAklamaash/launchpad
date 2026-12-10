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

## VM (Docker host): `vm_docker`

`azure_vm` compute (F10 *VM compute kind*): an Ubuntu 24.04 LTS Linux VM.
- Networking: a static public IP with DNS label `<name>-host`, and an NSG allowing only 80/443.
- Access: no SSH rule; password login off. Operators sign in through Entra ID (`AADSSHLoginForLinux`, which needs the system-assigned identity) or Run Command.
- Azure insists on an admin key, so the module generates one that is never used.
- Cloud-init is the same template as `ec2_docker` and `gce_docker`.

Needs actions that policy.json v1 lacks:
- `Microsoft.Compute/virtualMachines/*` (including extensions);
- `Microsoft.Compute/disks/*`;
- `Microsoft.Network/networkInterfaces/*`.

## How the worker runs it

`TerraformWorker.provision` / `destroy` hand any provider with a `terraform_layout` to
`api/services/layout_provisioner.py`, which only talks to the adapter ports:
`provisioning_credentials` (Terraform provider env vars), `ensure_state_backend`, and
`render_terraform` (`api/cloud_providers/terraform_layout.py` + `{gcp,azure}/terraform.py`).
The rendered roots for every compute type are committed under `examples/` and pinned by
`api/tests/test_terraform_layout.py`; regenerate with
`python -m api.cloud_providers.terraform_examples --write` from `infrastructure-service/`.

It is **off** unless `REAL_PROVISIONING_PROVIDERS` lists the provider, and unreachable today
anyway: Preview providers refuse onboarding outside demo deployments, and demo
infrastructures take the simulation path. Differences from AWS, on purpose:
- a failed apply is **not** auto-destroyed (the message says resources stay in the account);
- no nuke parity (F10 defers it); Cloud SQL keeps `deletion_protection = true`, so destroying
  an infrastructure that still has a Cloud SQL database fails until that is lifted.

## Serverless runtime: Container Apps operations

application-service runs Container Apps deploy, rollback, stop/start, logs, metrics and custom-domain binding through
the internal `runtime-operation` broker. The broker renders `api/cloud_providers/azure/runtime_operations.json`, pinned
by `api/tests/golden/runtime_ops/azure_*.json`.

Beyond `Microsoft.App/containerApps/*` (v1), a real run needs grants v1 lacks:
- AcrPull for the workloads identity, already listed above;
- AcrPush on the registry for the Launchpad service principal: the platform builder pushes images with the ACR
  refresh token that the broker's `registry_login` exchanges for the principal's ARM token;
- *Log Analytics Reader* on the environment's workspace for the `api.loganalytics.io` log query;
- `Microsoft.KeyVault` secret read for the identity when apps reference database secrets.

Unverified until a real run:
- the accepted cpu/memory pairs;
- binding a custom domain with `bindingType: Disabled` before a managed certificate exists.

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
   - A Terraform state backend. `api/cloud_providers/azure/state_backend.py` creates it with
     idempotent ARM PUTs (storage account `lptf<hash>` with shared keys and public blob access
     off, then container `tfstate`), which needs `Microsoft.Storage/storageAccounts/*`; the
     azurerm backend then authenticates with Entra ID (`use_azuread_auth`), which needs
     *Storage Blob Data Contributor* on that account.
   Each is a `version` bump and a `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump.
   - Inside an AKS cluster: the service principal needs an *Azure Kubernetes Service RBAC*
     role (e.g. Cluster Admin) on the cluster for the bearer that
     `internal/infrastructures/cluster-access/` mints (`api/cloud_providers/azure/cluster_access.py`)
     to be authorized. That is another role assignment v1 cannot make.
3. Unconfirmed (needs a real run): whether AKS creates its node resource group with an
   RG-scoped principal, and the Container Apps subnet size (the module uses a /23).
4. A first `apply` per compute type with and without each database engine, then `destroy`.
