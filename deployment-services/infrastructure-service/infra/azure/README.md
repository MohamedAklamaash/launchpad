# Customer-account Terraform: Azure (Beta)

**Status: never applied.** Launchpad has no Azure subscription to run these against. They
pass `terraform fmt` and `terraform validate` in CI (job `check-terraform`) and nothing more.
Azure in the dashboard is Beta (live, real-capable, not yet verified on a real account) and runs on
the demo simulation unless the operator turns its real path on; see *What real validation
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

It is **off** unless `REAL_PROVISIONING_PROVIDERS` lists the provider; demo infrastructures take
the simulation path. With keyless trust (default), Terraform reads fresh Launchpad tokens from a loopback
endpoint (`ARM_OIDC_REQUEST_URL`). Differences from AWS, on purpose:
- a failed apply is **not** auto-destroyed (the message says resources stay in the account);
- no nuke parity (F10 defers it); Cloud SQL keeps `deletion_protection = true`, so destroying
  an infrastructure that still has a Cloud SQL database fails until that is lifted.

## Serverless runtime: Container Apps operations

application-service runs Container Apps deploy, rollback, stop/start, logs, metrics and custom-domain binding through
the internal `runtime-operation` broker. The broker renders `api/cloud_providers/azure/runtime_operations.json`, pinned
by `api/tests/golden/runtime_ops/azure_*.json`.

Grants these rely on (v3): `Microsoft.App/containerApps/*`; AcrPull for the workloads identity (made by
the `acr` module under the role-assignment condition); `Microsoft.OperationalInsights/workspaces/*`, which
includes the workspace query the logs operation runs; Key Vault secret read for the identity through the
vault's access policy (`keyvault` module). Images build with ACR Tasks inside the registry
(`build_*` operations), so the principal needs no AcrPush.

Unverified until a real run:
- the accepted cpu/memory pairs;
- binding a custom domain with `bindingType: Disabled` before a managed certificate exists.

## What real validation needs

1. An Azure subscription and a run of the setup command (keyless by default: an app registration
   with a federated credential; no secret).
2. Policy v3 carries what the modules need as far as the code shows: Key Vault (access-policy model;
   destroy leaves the vault soft-deleted because purging is a subscription-scope action), the state
   storage account plus blob data actions (Entra ID auth), AKS data actions for the brokered bearer,
   and `roleAssignments` read/write/delete limited by an ABAC condition on Launchpad's own assignment
   to AcrPull and Network Contributor (the `acr` module's AcrPull for the workload identity; the `aks`
   module's Network Contributor and kubelet AcrPull).
3. Unconfirmed (needs a real run): that the ABAC condition is accepted on a custom role at
   resource-group scope in every tenant; whether AKS creates its node resource group with an RG-scoped
   principal; the Container Apps subnet size (the module uses a /23).
4. A first `apply` per compute type with and without each database engine, then `destroy`.
