# Connect Azure

**Status: Preview.** The Azure onboarding script and role are tested against a stubbed `az`,
and the Azure flow runs end to end in Launchpad's demo mode. They have not yet been run
against a real Azure subscription by the Launchpad team. AWS is the verified provider.
Outside demo deployments Azure cannot be selected.

## What happens

You run one script in Azure Cloud Shell. It connects **one resource group** to Launchpad:
the role lets Launchpad manage resources inside that group and nowhere else. Real
provisioning and deploys are not enabled yet; on demo deployments they are simulated.

The script:

1. Creates the resource group if it does not exist. By default it is named
   `launchpad-<last part of your infrastructure id>`; set `LAUNCHPAD_RESOURCE_GROUP` to use an
   existing group instead.
2. Registers the Azure resource providers Launchpad needs.
3. Creates a custom role, `Launchpad Deployer <resource group> <subscription prefix>`, that can
   only be assigned on that resource group.
4. Creates an app registration and service principal, `launchpad-<resource group>`.
5. Assigns the custom role to it on the resource group.
6. Creates one client secret and sends it straight to Launchpad over HTTPS.

## Before you start

- An Azure subscription.
- Owner (or Contributor + User Access Administrator) on the subscription or the resource
  group, and permission to create app registrations in your Microsoft Entra tenant.
- The command from the Launchpad dashboard: **New infrastructure → Azure → pick compute →
  region → Copy command**. It is pre-filled with your subscription id, a one-time token and
  the callback address.

## Run it

1. Open [Azure Cloud Shell](https://shell.azure.com) (Bash).
2. Paste the command from the dashboard and press Enter.
3. Return to the dashboard. It moves on by itself once the script reports back.

The command looks like this (the dashboard fills in the values):

```bash
export LAUNCHPAD_INFRA_ID=<infrastructure id>
export LAUNCHPAD_AZURE_SUBSCRIPTION_ID=<your subscription id>
export LAUNCHPAD_REGION=eastus
export LAUNCHPAD_COMPUTE_TYPE=container_apps     # or aks
export LAUNCHPAD_CALLBACK_URL=https://<launchpad>/api/infrastructures/onboarding/callback
export LAUNCHPAD_ONBOARDING_TOKEN=<one-time token>
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned ref>/app_scripts/create_azure_service_principal.sh | bash
```

To see every change without making any, add `--dry-run`:
`... | bash -s -- --dry-run`. No secret is created and Launchpad is not contacted.

The script is safe to run again. A rerun updates the role to the current policy and, on the
first-connection path, replaces the client secret (the old one is revoked).

## Exactly what is granted

<!-- BEGIN GENERATED: azure-permissions — source: deployment-services/infrastructure-service/api/cloud_providers/azure/policy.json -->
Policy version **2**. Custom role `Launchpad Deployer <resource group> <subscription prefix>`, assignable only to the resource group you connect.

| Action | Only for | Why |
|---|---|---|
| `Microsoft.Resources/subscriptions/resourceGroups/read` | all | Read the resource group itself. |
| `Microsoft.Resources/deployments/*` | all | Run the ARM deployments that create resources in this resource group. |
| `Microsoft.Network/virtualNetworks/*` | all | Create the virtual network and subnets. |
| `Microsoft.Network/networkSecurityGroups/*` | all | Network security groups for those subnets. |
| `Microsoft.Network/publicIPAddresses/*` | all | The public IP your apps are reached on. |
| `Microsoft.Network/privateDnsZones/*` | all | Private DNS so apps reach databases over private addresses. |
| `Microsoft.Network/privateEndpoints/*` | all | Private endpoints for databases. |
| `Microsoft.ContainerRegistry/registries/*` | all | Private image registry for your apps. |
| `Microsoft.ManagedIdentity/userAssignedIdentities/*` | all | The managed identity your apps run as. |
| `Microsoft.OperationalInsights/workspaces/*` | all | Log Analytics workspace for runtime logs. |
| `Microsoft.Insights/diagnosticSettings/*` | all | Send resource logs to that workspace. |
| `Microsoft.Insights/metrics/read` | all | Read your apps' metrics. Read only. |
| `Microsoft.Insights/metricDefinitions/read` | all | List the metrics available. Read only. |
| `Microsoft.DBforPostgreSQL/flexibleServers/*` | all | Azure Database for PostgreSQL servers you add. |
| `Microsoft.DBforMySQL/flexibleServers/*` | all | Azure Database for MySQL servers you add. |
| `Microsoft.Cache/redis/*` | all | Azure Cache for Redis instances you add. |
| `Microsoft.CostManagement/*/read` | all | Show this resource group's cost in the dashboard. Read only. |
| `Microsoft.ContainerService/managedClusters/*` | AKS (Kubernetes) | Create the AKS cluster and deploy your apps into it. |
| `Microsoft.App/managedEnvironments/*` | Azure Container Apps | The Container Apps environment. |
| `Microsoft.App/containerApps/*` | Azure Container Apps | Create and update the container apps that run your apps. |
| `Microsoft.Compute/virtualMachines/*` | Azure VM (Docker host) | Create the Docker host VM, its Entra ID login extension and Run Command for deploys. Run Command runs code on the VM, so Launchpad can act as the VM's managed identity. |
| `Microsoft.Compute/disks/*` | Azure VM (Docker host) | The VM's OS disk. |
| `Microsoft.Network/networkInterfaces/*` | Azure VM (Docker host) | The VM's network interface. |

**What Launchpad cannot do**

- Cannot reach anything outside the one resource group you connect.
- Cannot assign roles or change access: the role has no Microsoft.Authorization action.
- Cannot read Key Vault secrets or storage account data.
- Cannot make subscription-level changes.
- Holds one client secret, created by the script, sealed at rest (AES-256-GCM) and replaced every time you re-run the script.
<!-- END GENERATED -->

## The client secret

- It goes from Azure straight into a private temporary file (readable only by you) that is sent
  to Launchpad and deleted when the script exits. It is never printed and never appears on a
  command line.
- Launchpad stores it sealed with AES-256-GCM and never shows it again.
- It is valid for one year. Running the script again replaces it.
- A policy refresh (the dashboard's **Refresh policy** command) does not create a new secret.

## If something goes wrong

The script stops at the first problem, says what to fix, and changes nothing after that
point. Everything it already did is safe to keep. Fix the cause and run the same command again.

| Message | What to do |
|---|---|
| `az is not signed in` | `az login` |
| `created for subscription 'X', but the active subscription is 'Y'` | `az account set --subscription X` |
| `You need Owner (or Contributor + User Access Administrator)...` | Ask a subscription owner to run it |
| `Azure is still propagating the new role or principal` | Nothing; the script waits and retries. If it gives up, run the command again in a minute |
| `Launchpad did not accept the onboarding callback` | Follow the reason printed under it; for an expired token, click **Show setup command** in the dashboard and run the new one |

## Disconnect

This removes Launchpad's access. The resource group and everything in it stay.

```bash
az ad app delete --id <client id printed at the end of the script>
az role definition delete --name "Launchpad Deployer <resource group> <subscription prefix>" \
  --scope /subscriptions/<subscription id>/resourceGroups/<resource group>
```

Deleting the app registration also deletes its service principal, its secret and its role
assignment.

## Exit export and evidence pack

Both downloads are on the infrastructure's settings sheet, for the owner only. The exit export
asks you to sign in again first. Neither one changes anything in your subscription.

- **Exit export** (zip):
  - `README.md` lists what Launchpad created: the custom role, the app registration and
    service principal, the role assignment, the client secret's name, the network, runtime,
    registry, databases and each app.
  - `REVOCATION.md` gives the commands above with your client id, role name and scope filled
    in. It warns you when other Launchpad infrastructures share the same resource group's
    access.
  - `terraform/` holds the configuration and modules for this infrastructure, with the Blob
    state backend.
  - `apps/` holds each app's Container Apps container spec or AKS manifest, with every env
    value redacted.
  - `build/env.example` lists each repository and branch.
- **Evidence pack** (zip):
  - the custom role rendered from `policy.json`;
  - the policy version applied and required;
  - what Launchpad can and cannot do;
  - how the role is bound to your resource group;
  - the Terraform modules in use;
  - an honest limitations section.

  It does not check live drift for Azure yet, and says so.

Azure is in Preview: Launchpad has never run this Terraform against a real subscription. On a
demo deployment both downloads say that every value in them is simulated.
