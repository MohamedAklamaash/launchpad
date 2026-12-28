# Connect Azure

**Status: Beta: live, real-capable, not yet verified on a real account.** The Azure onboarding script and role are tested against a stubbed `az`,
and the Azure flow runs end to end in Launchpad's demo mode. They have not yet been run
against a real Azure subscription by the Launchpad team. AWS is the verified provider.
Outside demo deployments Azure can be selected only when the Launchpad operator turns its real path on
(`docs/MULTICLOUD_REAL.md`); that path is mock-verified and has never run against a real tenant.

**Image builds.** Images build in your own subscription with ACR Tasks on your infrastructure's
registry. The source goes to the registry's own upload storage through a one-blob SAS link, and Launchpad's
existing role already covers it. On demo deployments builds are simulated. Mock-verified only.

## Three ways Launchpad can connect

| | Keyless (federated credential, default) | Launchpad's app (consent) | Client secret (older) |
|---|---|---|---|
| Who Launchpad signs in as | An app registration the script creates in your tenant | Launchpad's own multi-tenant Microsoft Entra app | An app registration the script creates in your tenant |
| What Launchpad stores for you | Nothing secret: your tenant, subscription, resource group and app ids | Nothing secret: your tenant, subscription and resource group ids | That app's client secret, sealed with AES-256-GCM |
| How it signs in | A 5-minute token from Launchpad's OIDC issuer, exchanged through the app's federated identity credential | A certificate Launchpad holds, never stored in your tenant | The client secret |
| What you do | Run the script | A tenant admin grants consent once, then you run the script | Run the script |
| Used when | The Launchpad deployment runs its OIDC issuer (`LAUNCHPAD_OIDC_ISSUER`) | The deployment has its Azure app configured and the operator chose it (`AZURE_DEFAULT_TRUST_MODE=consent`) | Neither is configured, and infrastructures connected before keyless existed |

All three give Launchpad the same custom role on **one resource group** and nothing else. The
dashboard picks the mode; the command it gives you already carries it.

## What happens (keyless)

The script creates the resource group, custom role, app registration and role assignment exactly
as in the client-secret mode below, but it creates **no client secret**. Instead it adds one
federated identity credential to the app, named `launchpad-infra-<infrastructure id>`:

| Field | Value |
|---|---|
| Issuer | Launchpad's OIDC issuer, for example `https://launchpad1.aklamaash.me` (its keys are published at `/.well-known/jwks.json`) |
| Subject | `infra:<infrastructure id>`: this one infrastructure, matched exactly |
| Audience | `api://AzureADTokenExchange` |

Whenever Launchpad needs access it signs a token for that subject, valid for 5 minutes, and
exchanges it with Microsoft Entra for an access token of your app (`client_assertion`). A Terraform
run reads fresh tokens from a loopback endpoint inside Launchpad's worker for as long as it runs,
so no long-lived token exists. A token Launchpad signs for any other infrastructure carries another
subject, which your credential does not accept.

Before it accepts the connection, Launchpad (in real mode) exchanges a token and reads the resource
group. A new federated credential can take a minute or two to work; until then the callback answers
`federation_pending` and the script tells you to run it again.

**Switching an older client-secret connection:** run the *Refresh role* command the dashboard shows.
It adds the federated credential; once Launchpad has signed in with it, Launchpad deletes the sealed
secret and the script deletes the secret from your app.

**Disconnect:** `az ad app delete --id <client id>` removes the app, its federated credential and its
role assignment (see *Disconnect* below for the role definition).

Keyless Azure is **Beta**: tested against a stubbed `az` and Entra, never yet against a real tenant.

## What happens (Launchpad's app)

1. **Grant admin consent.** The setup page shows *Open the consent page*. A Global
   Administrator, Privileged Role Administrator or Cloud Application Administrator of your
   tenant accepts it. That adds Launchpad's app to your tenant as a service principal. It
   grants no access to any resource: the app asks for no Microsoft Graph or other API
   permission. The link is tied to this one infrastructure, works once, and expires after 24
   hours. The page notices when consent is granted.
2. **Run the script** in Azure Cloud Shell. It:
   1. creates the resource group if it does not exist (default
      `launchpad-<last part of your infrastructure id>`; set `LAUNCHPAD_RESOURCE_GROUP` to
      use an existing one);
   2. registers the Azure resource providers Launchpad needs;
   3. creates the custom role `Launchpad Deployer <resource group> <subscription prefix>`,
      assignable only on that resource group;
   4. creates the service principal for Launchpad's app, but only if consent has not
      already created it;
   5. assigns the custom role to it on the resource group;
   6. tags the resource group `launchpad-infra-<infrastructure id>`. Launchpad's app is
      shared by every customer and its role cannot write tags. Launchpad refuses to act in
      a resource group without the tag for that infrastructure, so nobody can point their
      own Launchpad infrastructure at your group;
   7. reports your tenant, subscription and resource group to Launchpad. No secret is created,
      printed or sent.

Launchpad checks that the tenant the script reports is the one that granted consent. Once
real provisioning is enabled, it also checks that its app can read the resource group and
find the tag, before it accepts the connection and before every Terraform run.

## What happens (client secret)

The script does steps 2.1 to 2.5 above for an app registration it creates,
`launchpad-<resource group>`, then creates one client secret and sends it straight to
Launchpad over HTTPS.

Real provisioning and deploys run only when the operator turns Azure on (`docs/MULTICLOUD_REAL.md`);
on demo deployments they are simulated.

## What the dashboard can see

Once the resource group is connected, the dashboard also shows what already exists in it: AKS
clusters, Container Apps environments and apps, Azure Database for PostgreSQL and MySQL servers,
Azure Cache for Redis, load balancers and application gateways, each marked as created by
Launchpad or not. That inventory is read only (the GET calls and the `/read` actions they rely on
are listed under *Exactly what is granted*), covers the one resource group the role is scoped to
and nothing else in the subscription, and never lists cluster credentials, container app secrets
or environment variables. A read the role is not allowed to make shows as "no access" for that one
inventory.

## Before you start

- An Azure subscription.
- Owner (or Contributor + User Access Administrator) on the subscription or the resource
  group.
- Launchpad's app: someone who can grant tenant-wide admin consent. Client secret: permission
  to create app registrations in your Microsoft Entra tenant.
- The command from the Launchpad dashboard: **New infrastructure → Azure → pick compute →
  region → Copy command**. It is pre-filled with your subscription id, a one-time token and
  the callback address.

## Run it

1. Launchpad's app only: open the consent link on the setup page, sign in as a tenant admin
   and accept. You return to the infrastructure's page.
2. Open [Azure Cloud Shell](https://shell.azure.com) (Bash).
3. Paste the command from the dashboard and press Enter.
4. Return to the dashboard. It moves on by itself once the script reports back.

The command looks like this (the dashboard fills in the values):

```bash
export LAUNCHPAD_INFRA_ID=<infrastructure id>
export LAUNCHPAD_AZURE_SUBSCRIPTION_ID=<your subscription id>
export LAUNCHPAD_REGION=eastus
export LAUNCHPAD_COMPUTE_TYPE=container_apps     # or aks
export LAUNCHPAD_CALLBACK_URL=https://<launchpad>/api/infrastructures/onboarding/callback
export LAUNCHPAD_ONBOARDING_TOKEN=<one-time token>
export LAUNCHPAD_AZURE_TRUST_MODE=consent                     # Launchpad's app only
export LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID=<Launchpad app id>  # Launchpad's app only
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned ref>/app_scripts/create_azure_service_principal.sh | bash
```

To see every change without making any, add `--dry-run`:
`... | bash -s -- --dry-run`. No secret is created and Launchpad is not contacted.

The script is safe to run again. A rerun updates the role to the current policy. In
client-secret mode, a rerun on the first-connection path also replaces the client secret
(the old one is revoked).

Infrastructures that you point at the same resource group (`LAUNCHPAD_RESOURCE_GROUP`) share its
custom role. The script records the compute types the group serves in the tag
`launchpad-compute-types` (for example `aks+container_apps`) and writes the actions of all of
them, so connecting a second infrastructure of another compute type never strips the first
one's actions. Each of them then acts with that union inside the group. For a role created
before the tag existed, a compute type counts as served while the role holds that type's own
actions. To stop serving a compute type, delete its infrastructures, remove the type from the
tag, and run the script again.

## Exactly what is granted

<!-- BEGIN GENERATED: azure-permissions — source: deployment-services/infrastructure-service/api/cloud_providers/azure/policy.json -->
Policy version **5**. Custom role `Launchpad Deployer <resource group> <subscription prefix>`, assignable only to the resource group you connect.

| Action | Only for | Why |
|---|---|---|
| `Microsoft.App/containerApps/read` | all | Discovery: list the container apps already in the resource group and read their FQDN, revision and status. Read only; no secrets. |
| `Microsoft.App/managedEnvironments/read` | all | Discovery: list the Container Apps environments already in the resource group. Read only. |
| `Microsoft.Authorization/roleAssignments/delete` | all | Remove those same AcrPull and Network Contributor assignments on destroy (the same condition applies). |
| `Microsoft.Authorization/roleAssignments/read` | all | Read the role assignments Terraform made, to keep them in sync. |
| `Microsoft.Authorization/roleAssignments/write` | all | Let your apps pull images (AcrPull) and the AKS cluster use its subnet and ingress IP (Network Contributor). A condition on Launchpad's own role assignment allows these two roles only. |
| `Microsoft.Cache/redis/*` | all | Azure Cache for Redis instances you add. |
| `Microsoft.ContainerRegistry/registries/*` | all | Private image registry for your apps. |
| `Microsoft.ContainerService/managedClusters/agentPools/read` | all | Discovery: node pool sizes of those AKS clusters. Read only. |
| `Microsoft.ContainerService/managedClusters/read` | all | Discovery: list the AKS clusters already in the resource group and read their version, node count and status. Read only; no cluster credentials. |
| `Microsoft.CostManagement/*/read` | all | Show this resource group's cost in the dashboard. Read only. |
| `Microsoft.DBforMySQL/flexibleServers/*` | all | Azure Database for MySQL servers you add. |
| `Microsoft.DBforPostgreSQL/flexibleServers/*` | all | Azure Database for PostgreSQL servers you add. |
| `Microsoft.Insights/diagnosticSettings/*` | all | Send resource logs to that workspace. |
| `Microsoft.Insights/metricDefinitions/read` | all | List the metrics available. Read only. |
| `Microsoft.Insights/metrics/read` | all | Read your apps' metrics. Read only. |
| `Microsoft.KeyVault/vaults/*` | all | Create the Key Vault that holds your databases' connection secrets, and its access policies (management plane; secrets are written through those policies). |
| `Microsoft.ManagedIdentity/userAssignedIdentities/*` | all | The managed identity your apps run as. |
| `Microsoft.Network/applicationGateways/read` | all | Discovery: list the application gateways already in the resource group. Read only. |
| `Microsoft.Network/loadBalancers/read` | all | Discovery: list the load balancers already in the resource group. Read only. |
| `Microsoft.Network/networkSecurityGroups/*` | all | Network security groups for those subnets. |
| `Microsoft.Network/privateDnsZones/*` | all | Private DNS so apps reach databases over private addresses. |
| `Microsoft.Network/privateEndpoints/*` | all | Private endpoints for databases. |
| `Microsoft.Network/publicIPAddresses/*` | all | The public IP your apps are reached on. |
| `Microsoft.Network/virtualNetworks/*` | all | Create the virtual network and subnets. |
| `Microsoft.OperationalInsights/workspaces/*` | all | Log Analytics workspace for runtime logs. |
| `Microsoft.Resources/deployments/*` | all | Run the ARM deployments that create resources in this resource group. |
| `Microsoft.Resources/subscriptions/resourceGroups/read` | all | Read the resource group itself. |
| `Microsoft.Resources/subscriptions/resourceGroups/resources/read` | all | Discovery: one call that lists every resource in the resource group with its type, so the inventory marks what Launchpad created and what was already there. Read only. |
| `Microsoft.Storage/storageAccounts/*` | all | Create the Terraform state storage account (shared keys and public blob access off) and its tfstate container. |
| `Microsoft.Network/virtualNetworks/read` | all | Discovery: list the virtual networks and subnets already in the resource group (address space, delegations, NAT). Read only. |
| `Microsoft.Network/networkSecurityGroups/read` | all | Discovery: list the network security groups and summarize their rules (which ones admit the internet). Read only. |
| `Microsoft.Network/publicIPAddresses/read` | all | Discovery: list public IP addresses and whether each is attached. Read only. |
| `Microsoft.ContainerService/managedClusters/*` | AKS (Kubernetes) | Create the AKS cluster and deploy your apps into it. |
| `Microsoft.App/managedEnvironments/*` | Azure Container Apps | The Container Apps environment. |
| `Microsoft.App/containerApps/*` | Azure Container Apps | Create and update the container apps that run your apps. |
| `Microsoft.Compute/virtualMachines/*` | Azure VM (Docker host) | Create the Docker host VM, its Entra ID login extension and Run Command for deploys. Run Command runs code on the VM, so Launchpad can act as the VM's managed identity. |
| `Microsoft.Compute/disks/*` | Azure VM (Docker host) | The VM's OS disk. |
| `Microsoft.Network/networkInterfaces/*` | Azure VM (Docker host) | The VM's network interface. |

**Data actions** (Entra ID data plane, same scope): `Microsoft.ContainerService/managedClusters/*`, `Microsoft.Storage/storageAccounts/blobServices/containers/blobs/*`

**Role assignments it can make:** only AcrPull (`7f951dda-4ed3-4680-a7ca-43fe172d538d`) and Network Contributor (`4d97b98b-1d4f-4787-a291-c67834d212e7`), enforced by this condition on Launchpad's own role assignment:

```
((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {7f951dda-4ed3-4680-a7ca-43fe172d538d, 4d97b98b-1d4f-4787-a291-c67834d212e7})) AND ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {7f951dda-4ed3-4680-a7ca-43fe172d538d, 4d97b98b-1d4f-4787-a291-c67834d212e7}))
```

**What the dashboard's inventory reads** (list and get calls only; nothing is created or changed)

| Inventory | API calls | Action it relies on | Discarded from the response |
|---|---|---|---|
| Virtual networks and subnets | `Microsoft.Network/virtualNetworks (list by resource group)` | `Microsoft.Network/virtualNetworks/read` | nothing sensitive is returned |
| Network security groups | `Microsoft.Network/networkSecurityGroups (list by resource group)` | `Microsoft.Network/networkSecurityGroups/read` | nothing sensitive is returned |
| Public IP addresses | `Microsoft.Network/publicIPAddresses (list by resource group)` | `Microsoft.Network/publicIPAddresses/read` | nothing sensitive is returned |
| AKS clusters | `Microsoft.ContainerService/managedClusters (list by resource group)`, `Microsoft.ContainerService/managedClusters/agentPools (list)` | `Microsoft.ContainerService/managedClusters/read` | `properties.linuxProfile`, `properties.servicePrincipalProfile`, `properties.windowsProfile` |
| Container Apps | `Microsoft.App/managedEnvironments (list by resource group)`, `Microsoft.App/containerApps (list by resource group)` | `Microsoft.App/containerApps/read` | `properties.template.containers.env`, `properties.configuration.secrets`, `properties.configuration.registries` |
| Azure Database and Cache servers | `Microsoft.DBforPostgreSQL/flexibleServers (list by resource group)`, `Microsoft.DBforMySQL/flexibleServers (list by resource group)`, `Microsoft.Cache/redis (list by resource group)` | `Microsoft.DBforPostgreSQL/flexibleServers/*` | `properties.administratorLogin`, `properties.accessKeys` |
| Load balancers and application gateways | `Microsoft.Network/loadBalancers (list by resource group)`, `Microsoft.Network/applicationGateways (list by resource group)` | `Microsoft.Network/loadBalancers/read` | `properties.sslCertificates`, `properties.authenticationCertificates` |
| Everything in the resource group (type and tags) | `resourceGroups/{name}/resources (list)` | `Microsoft.Resources/subscriptions/resourceGroups/resources/read` | nothing sensitive is returned |

**What Launchpad cannot do**

- Cannot reach anything outside the one resource group you connect.
- Cannot assign any role but AcrPull and Network Contributor, and only inside the resource group: an ABAC condition on its own role assignment (Owner, Contributor, User Access Administrator and every other role are refused).
- Cannot read storage account data outside its Terraform state blobs. It can manage Key Vault access policies in the resource group, which is how Terraform stores your database secrets; keep other vaults out of that resource group.
- Cannot make subscription-level changes.
- Through Launchpad's own Azure app (consent), stores no secret for your tenant and only works in a resource group tagged for that infrastructure. Older connections hold one client secret, created by the script, sealed at rest (AES-256-GCM) and replaced every time you re-run the script.
<!-- END GENERATED -->

## The client secret (older connections)

- It goes from Azure straight into a private temporary file (readable only by you) that is sent
  to Launchpad and deleted when the script exits. It is never printed and never appears on a
  command line.
- Launchpad stores it sealed with AES-256-GCM and never shows it again.
- It is valid for one year. Running the script again replaces it.
- A policy refresh (the dashboard's **Refresh policy** command) does not create a new secret.

### Switching to Launchpad's app

Both modes keep working side by side. To move an existing client-secret infrastructure to
Launchpad's app, take the **Refresh policy** command from the dashboard and add these two
lines before the `curl`:

```bash
export LAUNCHPAD_AZURE_TRUST_MODE=consent
export LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID=<Launchpad app id>
```

The script creates Launchpad's service principal in your tenant (you, or a tenant admin, need
the rights to do that), assigns it the same role, and tags the resource group. Launchpad
checks the tenant is the one the infrastructure is connected to (and, once real provisioning is
on, that its app can read the tagged group), then deletes the stored secret. The script then
prints the `az ad app delete` command for the old app registration. It never deletes it for
you. From then on, the dashboard's Refresh command is in consent mode.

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
| `Grant admin consent for Launchpad's Azure app first` | Open the consent link on the setup page as a tenant admin, accept, run the command again |
| `This tenant is not the one that granted admin consent` | Run the command signed in to the tenant whose admin consented, or get a fresh link (**Show setup command**) and consent from this tenant |
| `cannot read resource group ... yet` / `not tagged for this infrastructure` | Wait a minute for the role assignment to apply and run the same command again; make sure you ran the command for this infrastructure |

## Disconnect

To remove **everything** (every resource Launchpad created, down to the last billable one, and
then this access), use the dashboard's *Delete everything* and then `delete_azure_launchpad.sh`, which also has
a read-only `--verify` leftover report with cost estimates. See
[`TEARDOWN_GCP_AZURE.md`](TEARDOWN_GCP_AZURE.md). The commands below remove only the access.

This removes Launchpad's access. The resource group and everything in it stay.

Launchpad's app:

```bash
az role assignment delete --assignee <Launchpad app id> \
  --role "Launchpad Deployer <resource group> <subscription prefix>" \
  --scope /subscriptions/<subscription id>/resourceGroups/<resource group>
az role definition delete --name "Launchpad Deployer <resource group> <subscription prefix>" \
  --scope /subscriptions/<subscription id>/resourceGroups/<resource group>
az ad sp delete --id <Launchpad app id>   # optional: removes the app and its consent from the whole tenant
```

Client secret:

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

Azure is in Beta: Launchpad has never run this Terraform against a real subscription. On a
demo deployment both downloads say that every value in them is simulated. For infrastructures
connected through Launchpad's app, both describe the role assignment instead of an app
registration and secret.

## Honest limits of Launchpad's app (Beta)

- **One certificate, every tenant.** Launchpad signs in to every customer tenant with the same
  certificate. If it leaked, it would work in every resource group that gave Launchpad's app a
  role, until Launchpad rotates it. Your custom role and the resource-group tag limit what it
  can do in yours. The private key stays in Launchpad's service process. Terraform only gets a
  sign-in assertion valid for your tenant for at most an hour.
- **Consent alone proves little.** Microsoft does not sign the consent redirect, so Launchpad
  treats it only as a hint that you meant this tenant. What authorizes Launchpad is the
  role assignment plus the infrastructure's tag, both of which only you can write.
- **Never run against a real tenant yet.** Everything here is tested against a stubbed `az`,
  Entra token endpoint and ARM. *Checklist for the first real run* below lists what is
  unconfirmed.

## Checklist for the first real run (Launchpad's app)

Operator setup is in `deploy/ec2/RUNBOOK.md` §4e. Unconfirmed until a real tenant run:

1. Entra accepts the RS256 client assertion with an `x5t` (SHA-1) header for a multi-tenant
   app. Microsoft now recommends `x5t#S256` with PS256; switch if RS256 is refused.
2. `organizations/v2.0/adminconsent` with `scope=https://graph.microsoft.com/.default` creates
   the service principal for an app that declares no API permissions, and returns `tenant`
   and `admin_consent=True`.
3. azurerm (provider and the `azurerm` state backend) signs in with `ARM_USE_OIDC` and a
   certificate client assertion in `ARM_OIDC_TOKEN`. It is documented for federated tokens,
   and Entra treats both as `client_assertion`. Also check what happens when a Terraform run
   outlasts the 1-hour assertion.
4. `az ad sp create --id <app id>` by a non-admin owner after consent was not granted (expected:
   refused unless user consent to apps is allowed).
5. Tag propagation: `az tag update` is visible to the ARM read straight away, or within the
   30-second retry the callback asks for.

