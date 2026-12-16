# Connect Google Cloud

**Status: Preview.** The GCP onboarding script and policy are tested against a stubbed
`gcloud`, and the GCP flow runs end to end in Launchpad's demo mode. They have not yet been
run against a real Google Cloud project by the Launchpad team. AWS is the verified provider.

**Image builds.** On AWS, images are built by a CodeBuild project in your own account. Google Cloud
has no builder in your own project yet: on demo deployments builds are simulated, and outside
demo a real build is refused unless the Launchpad operator turns on the legacy builder, which
runs on Launchpad's side. Everything else this page describes lives in your project.

## What happens

You run one script in your own project, in Cloud Shell. It sets up two service accounts that
Launchpad uses, grants them a fixed list of roles, and tells Launchpad the project is ready.
Your apps, databases and images then live in **your** project and are billed to it.

| Service account | Who uses it | For what |
|---|---|---|
| `launchpad-deployer` | Launchpad | Creating the network, cluster or Cloud Run services, image registry and databases, and deploying your apps |
| `launchpad-runtime` | Your apps | Pulling images, writing logs and metrics, connecting to Cloud SQL |

`launchpad-deployer` can run workloads as `launchpad-runtime` and as no other service account.

## Before you start

- A Google Cloud project with billing enabled.
- Owner on the project, or Project IAM Admin + Service Usage Admin + Service Account Admin.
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
Policy version **4**.

**APIs the script enables**

| API | Why |
|---|---|
| `artifactregistry.googleapis.com` | Private image registry for your apps. |
| `cloudresourcemanager.googleapis.com` | Read project metadata and apply the role bindings below. |
| `compute.googleapis.com` | VPC network, subnets, Cloud NAT and load balancers. |
| `iam.googleapis.com` | The two service accounts this script creates. |
| `iamcredentials.googleapis.com` | Launchpad turns its short-lived federated token into a 1-hour token of launchpad-deployer (service account impersonation). |
| `logging.googleapis.com` | Runtime logs in the dashboard. |
| `monitoring.googleapis.com` | Metrics in the dashboard. |
| `redis.googleapis.com` | Memorystore for Redis databases. |
| `servicenetworking.googleapis.com` | Private IP connectivity for Cloud SQL and Memorystore. |
| `sqladmin.googleapis.com` | Cloud SQL for PostgreSQL and MySQL databases. |
| `storage.googleapis.com` | The Terraform state bucket the script creates for Launchpad in your project. |
| `sts.googleapis.com` | Security Token Service: exchanges Launchpad's signed token through your workload identity provider (keyless, no service account key). |

**Roles granted to `launchpad-deployer`** (project scope; this is the identity Launchpad uses)

| Role | Only for | Why |
|---|---|---|
| `roles/artifactregistry.admin` | all | Create the app image repository and push built images. |
| `roles/cloudsql.admin` | all | Create, resize and delete the Cloud SQL databases you add. |
| `roles/compute.networkAdmin` | all | Create the VPC, subnets, Cloud NAT, load balancers and static addresses. This role cannot change firewall rules. |
| `roles/iam.workloadIdentityPoolViewer` | all | Read the workload identity pool, so Launchpad can refuse a provider that trusts its issuer without pinning one infrastructure. |
| `roles/logging.viewer` | all | Read your apps' logs for the dashboard. Read only. |
| `roles/monitoring.viewer` | all | Read your apps' metrics for the dashboard. Read only. |
| `roles/redis.admin` | all | Create, resize and delete the Memorystore databases you add. |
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
| `roles/container.defaultNodeServiceAccount` | GKE Autopilot (Kubernetes) | Autopilot nodes run as launchpad-runtime. |

**What Launchpad cannot do**

- Cannot grant itself or anyone else more access: no Project IAM Admin, Owner or Editor role.
- Cannot act as any service account except launchpad-runtime.
- Cannot read Secret Manager secrets or your billing account, nor Cloud Storage data outside its own Terraform state bucket (lp-tfstate-...).
- Cannot touch other projects.
- Holds no key for your project: Launchpad reaches it only with a 5-minute token its OIDC issuer signs for one infrastructure, exchanged through your workload identity provider. Deleting that provider (or the pool) ends its access.
- On a Compute Engine (Docker host) infrastructure, reaches only VMs, disks and firewall rules whose names start with lp- (an IAM condition on a custom role). It cannot snapshot disks, create images, change project metadata or change IAM on any VM. Anything of yours named lp-* in the project is in reach, so a dedicated project is still the cleanest choice.
- Every Launchpad infrastructure in a project shares launchpad-deployer, which holds the grants of every compute type the project serves.
<!-- END GENERATED -->

## Credentials

The script creates **no service account key**. In this preview the connection records your
project and the `launchpad-deployer` account. Keyless access through Workload Identity
Federation, where no long-lived credential exists anywhere, is the next step on the roadmap.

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

## Disconnect

This removes Launchpad's access. Your apps and data stay in the project.

```bash
gcloud iam service-accounts delete launchpad-deployer@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
gcloud iam service-accounts delete launchpad-runtime@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
```

Deleting the accounts also removes their role bindings. The APIs the script enabled stay
enabled; disable them in the console if you no longer need them.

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

Google Cloud is in Preview: Launchpad has never run this Terraform against a real project. On a
demo deployment both downloads say that every value in them is simulated.
