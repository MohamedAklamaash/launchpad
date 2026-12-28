# Connect Google Cloud

**Status: Beta: live, real-capable, not yet verified on a real account.** The GCP onboarding script and policy are tested against a stubbed
`gcloud`, and the GCP flow runs end to end in Launchpad's demo mode. They have not yet been
run against a real Google Cloud project by the Launchpad team. AWS is the verified provider.
Outside demo deployments Google Cloud can be selected only when the Launchpad operator turns its real
path on (`docs/MULTICLOUD_REAL.md`); that path is mock-verified only.

**Image builds.** Images build in your own project with Cloud Build, running as `launchpad-builder`. That
account can only write build logs, read the build source bucket (`lp-build-...`, objects deleted after a
day) and push to your infrastructure's repository. On demo deployments builds are simulated. Mock-verified
only, like everything on this page.

## What happens

You run one script in your own project, in Cloud Shell. It sets up two service accounts that
Launchpad uses, grants them a fixed list of roles, and tells Launchpad the project is ready.
Your apps, databases and images then live in **your** project and are billed to it.

| Service account | Who uses it | For what |
|---|---|---|
| `launchpad-deployer` | Launchpad | Creating the network, cluster or Cloud Run services, image registry and databases, and deploying your apps |
| `launchpad-runtime` | Your apps | Pulling images, writing logs and metrics, connecting to Cloud SQL |

`launchpad-deployer` can run workloads as `launchpad-runtime` and as no other service account.

Once the project is connected, the dashboard also shows what already exists in it: GKE clusters,
Cloud Run services, Cloud SQL and Memorystore instances and load balancers, marked as created by
Launchpad or not. That inventory is read only (the calls are listed under *Exactly what is granted*),
covers the whole project because the roles are project-scoped, and never touches Secret Manager
payloads, cluster credentials or environment variables. A read the deployer is not allowed to make
shows as "no access" for that one inventory.

### Keyless access (Workload Identity Federation)

Launchpad holds **no key** for your project. When the dashboard's command carries
`LAUNCHPAD_OIDC_ISSUER` (every Launchpad that runs its own OIDC issuer), the script also creates:

| Object | Value |
|---|---|
| Workload identity pool | `launchpad` (shared by every Launchpad infrastructure in the project) |
| OIDC provider, one per infrastructure | `lp-<24 hex of sha256(infrastructure id)>`; issuer = Launchpad's issuer (for example `https://launchpad1.aklamaash.me`, keys at `/.well-known/jwks.json`); attribute mapping `google.subject=assertion.sub`; attribute condition `assertion.sub == 'infra:<infrastructure id>'`; allowed audience = the provider's own resource name |
| Impersonation | `roles/iam.workloadIdentityUser` on `launchpad-deployer` for exactly `principal://iam.googleapis.com/projects/<number>/locations/global/workloadIdentityPools/launchpad/subject/infra:<infrastructure id>`, never the whole pool |
| Terraform state bucket | `lp-tfstate-<20 hex of sha256(project id)>` in your region: uniform access, public access prevented, versioned. `launchpad-deployer` gets object access to this bucket only. Bucket names are global, so the script and Launchpad (before every Terraform run) refuse a bucket with this name that belongs to another project |

To act in your project, Launchpad signs a token valid for 5 minutes (subject `infra:<id>`, audience =
the provider), exchanges it at `sts.googleapis.com`, and impersonates `launchpad-deployer` for a
1-hour access token. A Terraform run reads fresh signed tokens from a loopback endpoint inside
Launchpad's worker, so it never needs a long-lived token. Before using a fresh token Launchpad
reads the pool and refuses to work if any provider that trusts its issuer does not pin exactly one
infrastructure, or accepts another audience: a token signed for any other Launchpad infrastructure
can then never reach your project.

**Infrastructures connected before keyless access** keep working in demo mode only. Run the
*Refresh policy* command from the infrastructure page: it adds the pool, provider and bucket, and
Launchpad switches the infrastructure once it has exchanged a token through them.

Keyless GCP is **Beta**: tested against a stubbed `gcloud` and stubbed Google endpoints, never yet
against a real project.

## Before you start

- A Google Cloud project with billing enabled.
- Owner on the project, or Project IAM Admin + Service Usage Admin + Service Account Admin +
  Workload Identity Pool Admin + Storage Admin.
- If your organization restricts workload identity providers
  (`constraints/iam.workloadIdentityPoolProviders`), Launchpad's issuer must be allowed. The script's
  preflight checks this, billing, the allowed locations (`constraints/gcp.resourceLocations`) and the
  APIs before changing anything (`LAUNCHPAD_PREFLIGHT_ONLY=1` runs only the preflight).
- The command from the Launchpad dashboard: **New infrastructure → Google Cloud → pick
  compute → region → Copy command**. It is pre-filled with your project id, a one-time token
  and the callback address.

## Run it

1. Open [Cloud Shell](https://shell.cloud.google.com) and select your project
   (`gcloud config set project YOUR_PROJECT_ID`).
2. Paste the command from the dashboard and press Enter.
3. Return to the dashboard. It moves on by itself once the script reports back.

The command looks like this (the dashboard fills in the values):

```bash
export LAUNCHPAD_INFRA_ID=<infrastructure id>
export LAUNCHPAD_GCP_PROJECT_ID=<your project id>
export LAUNCHPAD_COMPUTE_TYPE=cloud_run          # or gke_autopilot
export LAUNCHPAD_CALLBACK_URL=https://<launchpad>/api/infrastructures/onboarding/callback
export LAUNCHPAD_ONBOARDING_TOKEN=<one-time token>
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned ref>/app_scripts/create_gcp_service_account.sh | bash
```

To see every change without making any, add `--dry-run`:
`... | bash -s -- --dry-run`. Nothing is created and Launchpad is not contacted.

The script is safe to run again. Each run brings the two service accounts back to exactly the
current policy: it adds missing roles and removes roles that are no longer in it. It never
deletes anything else.

Every Launchpad infrastructure in a project shares the two service accounts. The script records
the compute types the project serves in `launchpad-deployer`'s description
(`launchpad:compute-types=cloud_run+gce`) and grants the roles of all of them, so connecting a
second infrastructure of another compute type never strips the first one's roles. It also
means every infrastructure in the project acts with that union. For a deployer created before
the record existed, a compute type counts as served while the deployer holds that type's own
roles. To stop serving a compute type, delete its infrastructures, remove the type from the
description, and run the script again.

A project connected for Compute Engine before policy v3 holds the old project-wide compute roles
and no record, so refresh it with `LAUNCHPAD_COMPUTE_TYPE=gce` first. A refresh for another compute
type in that project would otherwise drop the old roles without adding the v3 custom role.

## Exactly what is granted

<!-- BEGIN GENERATED: gcp-permissions — source: deployment-services/infrastructure-service/api/cloud_providers/gcp/policy.json -->
Policy version **8**.

**APIs the script enables**

| API | Why |
|---|---|
| `artifactregistry.googleapis.com` | Private image registry for your apps. |
| `cloudbuild.googleapis.com` | Cloud Build: your app images build in your project, as launchpad-builder. |
| `cloudresourcemanager.googleapis.com` | Read project metadata and apply the role bindings below. |
| `compute.googleapis.com` | VPC network, subnets, Cloud NAT and load balancers. |
| `iam.googleapis.com` | The two service accounts this script creates. |
| `iamcredentials.googleapis.com` | Launchpad turns its short-lived federated token into a 1-hour token of launchpad-deployer (service account impersonation). |
| `logging.googleapis.com` | Runtime logs in the dashboard. |
| `monitoring.googleapis.com` | Metrics in the dashboard. |
| `redis.googleapis.com` | Memorystore for Redis databases. |
| `secretmanager.googleapis.com` | Secret Manager: your databases' connection secrets (lp-* secrets only). |
| `servicenetworking.googleapis.com` | Private IP connectivity for Cloud SQL and Memorystore. |
| `sqladmin.googleapis.com` | Cloud SQL for PostgreSQL and MySQL databases. |
| `storage.googleapis.com` | The Terraform state bucket the script creates for Launchpad in your project. |
| `sts.googleapis.com` | Security Token Service: exchanges Launchpad's signed token through your workload identity provider (keyless, no service account key). |

**Roles granted to `launchpad-deployer`** (project scope; this is the identity Launchpad uses)

| Role | Only for | Why |
|---|---|---|
| `roles/artifactregistry.admin` | all | Create the app image repository and push built images. |
| `roles/cloudbuild.builds.editor` | all | Start, watch and cancel the Cloud Build builds of your app images. |
| `roles/cloudsql.admin` | all | Create, resize and delete the Cloud SQL databases you add. |
| `roles/compute.networkAdmin` | all | Create the VPC, subnets, Cloud NAT, load balancers and static addresses. This role cannot change firewall rules. |
| `roles/container.clusterViewer` | all | Discovery: list the GKE clusters already in your project and read their version, node count and status. Read only; no cluster credentials. |
| `roles/iam.workloadIdentityPoolViewer` | all | Read the workload identity pool, so Launchpad can refuse a provider that trusts its issuer without pinning one infrastructure. |
| `roles/logging.viewer` | all | Read your apps' logs for the dashboard. Read only. |
| `roles/monitoring.viewer` | all | Read your apps' metrics for the dashboard. Read only. |
| `roles/redis.admin` | all | Create, resize and delete the Memorystore databases you add. |
| `roles/run.viewer` | all | Discovery: list the Cloud Run services already in your project and read their URL, revision and status. Read only. |
| `roles/secretmanager.admin` | all | Store each database's connection secret (lp-* secrets only, by IAM condition). |
| `roles/servicenetworking.networksAdmin` | all | Peer the VPC with Google services so databases get private IPs. |
| `roles/container.admin` | GKE Autopilot (Kubernetes) | Create the GKE Autopilot cluster and deploy your apps into it. |
| `roles/run.admin` | Cloud Run | Create and update the Cloud Run services that run your apps. |
| `projects/PROJECT_ID/roles/launchpadGceDeployer` | Compute Engine (Docker host) | Custom role: create, start, stop and delete the Docker host VM, its boot disk and its one firewall rule. Bound with a condition, so it reaches only VMs, disks and firewall rules whose names start with lp-. No snapshots, images, project metadata or IAM changes. |

**Custom role `launchpadGceDeployer`** (Launchpad Docker host deployer): Created by create_gcp_service_account.sh. Bound to launchpad-deployer only for lp-* VMs, disks and firewall rules.

- `compute.addresses.use`
- `compute.disks.create`
- `compute.disks.delete`
- `compute.disks.get`
- `compute.disks.resize`
- `compute.disks.setLabels`
- `compute.disks.use`
- `compute.firewalls.create`
- `compute.firewalls.delete`
- `compute.firewalls.get`
- `compute.firewalls.update`
- `compute.globalOperations.get`
- `compute.images.useReadOnly`
- `compute.instances.create`
- `compute.instances.delete`
- `compute.instances.get`
- `compute.instances.getSerialPortOutput`
- `compute.instances.reset`
- `compute.instances.setLabels`
- `compute.instances.setMachineType`
- `compute.instances.setMetadata`
- `compute.instances.setServiceAccount`
- `compute.instances.setShieldedInstanceIntegrityPolicy`
- `compute.instances.setTags`
- `compute.instances.start`
- `compute.instances.stop`
- `compute.instances.update`
- `compute.instances.updateShieldedInstanceConfig`
- `compute.machineTypes.get`
- `compute.networks.updatePolicy`
- `compute.subnetworks.use`
- `compute.subnetworks.useExternalIp`
- `compute.zoneOperations.get`
- `compute.zones.get`

Bound with the IAM condition `launchpad-named-compute-v3`: Only VMs, disks and firewall rules named lp-*; other resource types the role's permissions name (operations, zones, subnetworks) pass.

```
(resource.type == 'compute.googleapis.com/Instance' && resource.name.extract('/instances/{name}').startsWith('lp-')) || (resource.type == 'compute.googleapis.com/Disk' && resource.name.extract('/disks/{name}').startsWith('lp-')) || (resource.type == 'compute.googleapis.com/Firewall' && resource.name.extract('/firewalls/{name}').startsWith('lp-')) || (resource.type != 'compute.googleapis.com/Instance' && resource.type != 'compute.googleapis.com/Disk' && resource.type != 'compute.googleapis.com/Firewall')
```

**Granted to `launchpad-deployer` on the `launchpad-runtime` service account only**

- `roles/iam.serviceAccountUser`: Run your apps as launchpad-runtime, and as no other service account.

**Roles granted to `launchpad-runtime`** (the identity your apps run as)

| Role | Only for | Why |
|---|---|---|
| `roles/artifactregistry.reader` | all | Pull your app images. |
| `roles/cloudsql.client` | all | Connect your apps to their Cloud SQL databases. |
| `roles/logging.logWriter` | all | Write your apps' logs. |
| `roles/monitoring.metricWriter` | all | Write your apps' metrics. |
| `roles/secretmanager.secretAccessor` | all | Your apps read their database connection secrets (lp-* secrets only, by IAM condition). |
| `roles/container.defaultNodeServiceAccount` | GKE Autopilot (Kubernetes) | Autopilot nodes run as launchpad-runtime. |

**What the dashboard's inventory reads** (list and get calls only; nothing is created or changed)

| Inventory | API calls | Role it relies on | Discarded from the response |
|---|---|---|---|
| VPC networks, subnetworks, firewalls, Cloud Routers and addresses | `networks.list`, `subnetworks.list`, `firewalls.list`, `routers.list`, `addresses.list` | `roles/compute.networkAdmin` | nothing sensitive is returned |
| GKE clusters | `projects.locations.clusters.list` | `roles/container.clusterViewer` | `masterAuth` |
| Cloud Run services | `projects.locations.services.list` | `roles/run.viewer` | `template.containers.env`, `template.volumes` |
| Cloud SQL instances | `instances.list` | `roles/cloudsql.admin` | `serverCaCert`, `settings.databaseFlags` |
| Memorystore for Redis | `projects.locations.instances.list` | `roles/redis.admin` | `authString` |
| Load balancers | `forwardingRules.aggregatedList`, `globalForwardingRules.list` | `roles/compute.networkAdmin` | nothing sensitive is returned |

**What Launchpad cannot do**

- Cannot grant itself or anyone else more access: no Project IAM Admin, Owner or Editor role.
- Cannot act as any service account except launchpad-runtime (your apps) and launchpad-builder (image builds).
- Cannot read your billing account, nor Cloud Storage data outside its own Terraform state and build source buckets. Secret Manager: only lp-* secrets, the ones Terraform creates for your databases (an IAM condition), though it can list secret names.
- Cannot touch other projects.
- Holds no key for your project: Launchpad reaches it only with a 5-minute token its OIDC issuer signs for one infrastructure, exchanged through your workload identity provider. Deleting that provider (or the pool) ends new access; a token already issued expires within the hour.
- On a Compute Engine (Docker host) infrastructure, reaches only VMs, disks and firewall rules whose names start with lp- (an IAM condition on a custom role). It cannot snapshot disks, create images, change project metadata or change IAM on any VM. Anything of yours named lp-* in the project is in reach, so a dedicated project is still the cleanest choice.
- Every Launchpad infrastructure in a project shares launchpad-deployer, which holds the grants of every compute type the project serves.
<!-- END GENERATED -->

## Credentials

The script creates **no service account key**, and Launchpad stores no credential for your project:
the connection records your project id and number, `launchpad-deployer`, the provider name and the
state bucket. Access comes only from Launchpad's 5-minute tokens, through the provider described
under *Keyless access*.

## If something goes wrong

The script stops at the first problem, says what to fix, and changes nothing after that
point. Everything it already did is safe to keep. Fix the cause and run the same command again.

| Message | What to do |
|---|---|
| `gcloud is not signed in` | `gcloud auth login` |
| `created for project 'X', but the active project is 'Y'` | `gcloud config set project X` |
| `You need Owner on the project...` | Ask a project owner to run it, or to grant you the roles listed in Before you start |
| `Enable billing on the project` | Link a billing account in the console |
| `Launchpad did not accept the onboarding callback` | Follow the reason printed under it; for an expired token, click **Show setup command** in the dashboard and run the new one |
| `federation_pending` | A new provider can take a minute or two to work. Wait, then run the same command again |
| `[FAIL] ... iam.workloadIdentityPoolProviders` | Ask an organization admin to allow Launchpad's issuer in that constraint |
| `The bucket name ... is taken by another project` | Contact Launchpad support; bucket names are global |

## Disconnect

To remove **everything** (every resource Launchpad created, down to the last billable one, and
then this access), use the dashboard's *Delete everything* and then `delete_gcp_launchpad.sh`, which also has
a read-only `--verify` leftover report with cost estimates. See
[`TEARDOWN_GCP_AZURE.md`](TEARDOWN_GCP_AZURE.md). The commands below remove only the access.

This removes Launchpad's access. Your apps and data stay in the project. Destroy the
infrastructure in Launchpad first, while Launchpad can still clean up.

The infrastructure page's **Disconnect** command runs the same script with `LAUNCHPAD_UNDO=1`
(or run it yourself with `--undo`). It deletes this infrastructure's provider and impersonation
binding; when no other Launchpad infrastructure uses the project (or with `--undo --all`) it also
deletes the pool, both service accounts and the custom role.

Deleted pools, providers and service accounts stay recoverable for about 30 days; running the setup
command again restores them. The state bucket is kept because it may still hold state; the undo
prints the command that deletes it. The APIs the script enabled stay enabled.

## Exit export and evidence pack

Both downloads are on the infrastructure's settings sheet, for the owner only. The exit export
asks you to sign in again first. Neither one changes anything in your project.

- **Exit export** (zip):
  - `README.md` lists what Launchpad created: the two service accounts and their role bindings,
    the enabled APIs, the network, runtime, registry, databases and each app.
  - `REVOCATION.md` gives the commands above with your project filled in. It warns you when
    other Launchpad infrastructures in the same project share the service accounts.
  - `terraform/` holds the configuration and modules for this infrastructure, with the GCS
    state backend.
  - `apps/` holds each app's Cloud Run container spec or GKE manifest, with every env value
    redacted.
  - `build/env.example` lists each repository and branch.
- **Evidence pack** (zip):
  - the role grants rendered from `policy.json`;
  - the policy version applied and required;
  - what Launchpad can and cannot do;
  - how the grants are bound to your project;
  - the Terraform modules in use;
  - an honest limitations section.

  It does not check live drift for Google Cloud yet, and says so.

Google Cloud is in Beta: Launchpad has never run this Terraform against a real project. On a
demo deployment both downloads say that every value in them is simulated.
