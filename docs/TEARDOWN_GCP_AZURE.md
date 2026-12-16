# Removing everything: Google Cloud and Azure

How an infrastructure on Google Cloud or Azure is deleted down to the last billable resource,
Launchpad's access included. The provider-neutral contract (the `TeardownPort`, the tag contract,
the orchestration order) is in `docs/TEARDOWN.md`; this page covers what is specific to the two
clouds.

**Status: Preview, mock-verified only.** Every path on this page has run against stubbed `gcloud` and
`az` CLIs and against fake GCP and ARM REST surfaces. None of it has run against a real project or
subscription: real GCP and Azure runs are on hold until the owner approves the rehearsals at the end
of this page.

## Two ways to delete

1. **Launchpad deletes it** (the dashboard's *Delete everything*). Launchpad runs the GCP or Azure
   `TeardownPort` (`api/cloud_providers/{gcp,azure}/teardown.py`) through the generic orchestrator:
   destroy, then sweep, then verify, then the access steps. Launchpad's own identity can delete what it
   created. It cannot delete its own access, so those come back as manual steps with commands.
2. **You delete it** with the customer-run script, in Cloud Shell, as an Owner:
   - `app_scripts/delete_gcp_launchpad.sh`
   - `app_scripts/delete_azure_launchpad.sh`

   Each script removes the resources and Launchpad's access in one run. Use it after step 1 to remove
   the access and to prove nothing is left, or alone when Launchpad can no longer reach the account.

Both scripts have the same flags as `delete_aws_role.sh` and `verify_cleanup.sh`:

| Flag | Does |
|---|---|
| `--dry-run` | Lists exactly what would be deleted. Changes nothing. |
| `--verify` | Read-only leftover report with a cost per day and the command to delete each leftover. |
| `--verify --json` | The same report as one JSON object in the `VerifyReport` shape (`checker: customer_script`), which Launchpad can store as the certificate. |
| (none) | Typed confirmation, then deletes everything, then runs `--verify` and exits with its code. |

The verifier exit codes:
- **0**: nothing billable is left.
- **2**: something billable is left.
- **3**: a scope could not be read, so "nothing left" cannot be claimed. Run it as an Owner. An API
  that is turned off counts as checked, since nothing of that kind can exist.

The costs come from `api/cloud_providers/{gcp,azure}/teardown_costs.json`. They are list-price
estimates and have not been checked against a bill. Each script embeds a generated copy, and
`test_teardown_cost_tables.py` fails when the copy drifts from the JSON.

## Google Cloud

**How resources are found.** Everything that takes labels carries `launchpad-infra=<infrastructure id>`
and `launchpad-managed=true`, set by Terraform's `labels` and by the Cloud Run deploy body. Networking
cannot be labelled, so it is found by the infrastructure's name prefix `lp-<sha256(id)[:12]>`
(`terraform_layout.resource_name`):
- the network, the subnet and the router with Cloud NAT;
- reserved addresses;
- firewall rules and NEGs on that network.

A GKE Ingress load balancer is followed from its forwarding rule (on the network, or on the reserved
`lp-…-ingress` address) to its proxy, URL map, backend services and health checks. That covers what
an Ingress leaves when the cluster goes before it.

**Delete order** (both the port and the script):
1. Cloud Run services (they hold subnet addresses), the GKE cluster, VMs.
2. Cloud SQL (deletion protection off first), then Memorystore.
3. Artifact Registry repositories (with every image), then Secret Manager secrets.
4. The load-balancer chain, NEGs and firewall rules.
5. The service-networking peering, the router and NAT, addresses, the subnet and the network.
6. This infrastructure's Terraform state objects (every version: the bucket is versioned).

Anything still "in use" is retried: up to five passes in the script, and `Retryable` in the port.

Terraform's own destroy (`LayoutProvisioner.destroy`) is safe on two counts:
- it first switches Cloud SQL's Terraform-side deletion protection off, only for instances already
  in the state;
- it abandons the service-networking peering instead of failing on "Producer services are still
  using this connection".

**Access** (what only the customer can remove):
- This infrastructure's workload identity provider and its impersonation binding.
- When no other Launchpad infrastructure uses the project (`ctx.scope_siblings`, or `--all` in the
  script), also:
  - the pool `launchpad`;
  - `launchpad-deployer`, `launchpad-runtime` and `launchpad-builder`, with their project role
    bindings;
  - the custom role `launchpadGceDeployer`;
  - the state and build buckets. A bucket is deleted only when it belongs to this project.

Deleted pools, providers and service accounts stay recoverable for about 30 days. A Cloud SQL
instance name stays reserved for about a week.

**Not created, so nothing to remove:** Cloud DNS records (custom domains are AWS-only), KMS keys, and
Cloud Build triggers (builds are one-off; their source objects expire after a day). The enabled APIs
stay on; they cost nothing.

## Azure

**Everything is in one resource group per infrastructure**, tagged `launchpad-infra=<id>`. The
Terraform state account `lptf<hash>` is the one untagged exception (`state_backend.py`), found by its
derived name.

| What | Launchpad (port) | Customer script |
|---|---|---|
| Tagged resources in the group, runtime Container Apps, the state account | deletes them, in dependency order, until the group lists none | deletes the whole group, if the setup script created it (tag `app=launchpad`); otherwise only the tagged resources and the state blob |
| The AKS node group `MC_<group>_<cluster>_<region>` (VMs, load balancer, public IPs) | records it before destroy; if it outlives the cluster it is a **manual, billable** leftover, because the group-scoped role cannot delete it | deletes it. A group that only matches by name is deleted only when its `managedBy` points into this group |
| Key Vault | goes to soft delete for 7 days: free, but the name stays reserved. Reported as **retained** (it does not block the certificate) with the purge command | purges it. A purge-protected vault is reported as retained with its purge date |
| Log Analytics workspace | deleted for good (`force=true`, `permanently_delete_on_destroy`) | goes with the group |
| Role assignment, custom role, app registration (or, in consent mode, the `launchpad-infra-<id>` tag) | **manual** | deletes them first, before any resource. Consent mode never deletes Launchpad's tenant-wide service principal unless `LAUNCHPAD_REMOVE_CONSENT=1` |

Launchpad writes no Azure DNS records and creates no subscription-level diagnostic settings or
activity-log exports, so there are none to remove.

## What only a real run can confirm

These were written from the API and CLI documentation, not observed:

GCP:
- The `gcloud` `--filter` and `--format` fields for Cloud Run (`metadata.labels.*`) and Memorystore.
- That deleting the network removes an abandoned service-networking peering.
- How long a subnet stays "in use" after Cloud Run's Direct VPC egress, which can be hours.
- That the `deletionProtectionEnabled` PATCH is accepted on an instance that never set it.

Azure:
- That `az group delete --yes` blocks until the group is gone.
- The fields `az keyvault list-deleted` returns: is `purgeProtectionEnabled` there?
- The `ME_` group naming, and whether the `MC_` and `ME_` groups carry tags.
- That the group-scoped custom role can delete each tagged type.
- Whether reading a deleted `MC_` group returns 404, 403, or 200 with `provisioningState: Deleting`
  to that role. Deleting is treated as gone.

Both:
- The cost tables, against a real bill.

## Supervised real-run teardown rehearsals

**For the owner to approve. Do not run without an explicit go-ahead and the cost quote below.** Run on
a sandbox project or subscription with nothing else in it, with a budget alert set first (GCP:
Billing > Budgets; Azure: Cost Management > Budgets, $10 with an email at 50%).

### Rehearsal G (Google Cloud), about 2 hours, estimated under $1

Cheapest footprint: Cloud Run, no database. A Cloud Run service at zero instances costs nothing.
Artifact Registry and the buckets cost cents. Cloud NAT is billed per VM using it, and there are none.

1. **Setup.** Owner: `gcloud auth login`, create the sandbox project with billing, and give me the
   project id. Set `REAL_PROVISIONING_PROVIDERS=gcp` on a non-production stack (never the tunnel
   host).
2. **Create.** Create the infrastructure (GCP, Cloud Run, `us-central1`) and run the setup command in
   Cloud Shell. Provision it and deploy `examples/hello-launchpad`. Record the times.
3. **Baseline.** `delete_gcp_launchpad.sh --dry-run`. Record the list; it is the expected inventory.
   Compare it with the dashboard's dry-run (`inventory()`).
4. **Drill: lost state.** Delete the state object by hand:
   `gcloud storage rm gs://lp-tfstate-…/infra/<id>/default.tfstate`. Terraform no longer knows anything.
5. **Delete.** *Delete everything* in the dashboard. Watch each step:
   - destroy reports `terraform.destroy` failed or empty (the state is gone);
   - sweep must still delete everything by label and prefix;
   - expect a few `Retryable` rounds.
   Record the wall time.
6. **Resume.** Interrupt the run once mid-sweep (restart the worker), then confirm it resumes and
   finishes.
7. **Prove it.** `delete_gcp_launchpad.sh --verify --json > report.json`. Expect exit 0, then post the
   report as the certificate. Then run the script without flags to remove the access, and run
   `--verify` again.
8. **Hand checks** in the console:
   - VPC networks: no `lp-…-vpc`; VPC network peering is empty.
   - Cloud Run, Artifact Registry and Secret Manager are empty.
   - IAM > Workload Identity Federation: the pool `launchpad` is deleted (it stays restorable for
     30 days); there are no `launchpad-*` service accounts.
   - Cloud Storage: no `lp-tfstate-*` or `lp-build-*`.
9. **Next day.** The billing report shows no line items after the delete time.
10. **Optional GKE pass** (about $0.25/h: the cluster fee plus Autopilot pods, under $2 for 2 hours).
    Repeat with `gke_autopilot` and an app with an Ingress. Before deleting, remove the cluster by
    hand first, so the Ingress load balancer is left behind; confirm the sweep follows it from the
    forwarding rule to the health check.

### Rehearsal Z (Azure), about 2 hours, estimated under $1

Cheapest footprint: Container Apps, no database. A consumption environment is free while idle. ACR
Basic is about $0.17/day. Log Analytics costs cents. Key Vault, the VNet and the identity are free.

1. **Setup.** Owner: `az login`, create the sandbox subscription, and give me the subscription id.
   Set `REAL_PROVISIONING_PROVIDERS=azure` on a non-production stack.
2. **Create.** Create the infrastructure (Azure, Container Apps, `eastus`, keyless) and run the setup
   command in Cloud Shell, letting it create the group. Provision it and deploy hello-launchpad.
3. **Baseline.** `delete_azure_launchpad.sh --dry-run`, and compare it with the dashboard's dry-run.
4. **Delete.** *Delete everything* in the dashboard. Confirm:
   - the Container App goes before the environment;
   - the state account goes last;
   - the Key Vault comes back **retained** with a purge command;
   - revoke_access lists the role assignment, the custom role and the app registration as manual.
5. **Prove it.** Run `delete_azure_launchpad.sh` (no flags). It removes the access, the now-empty
   group and the soft-deleted vault. Record `az keyvault list-deleted` before and after: this
   confirms the field names. Then run `--verify --json` and expect exit 0.
6. **Hand checks:**
   - Resource groups: no `launchpad-…`, no `ME_…`.
   - Key vaults > Manage deleted vaults: empty.
   - Entra ID > App registrations: no `launchpad-…`.
   - Subscriptions > Access control > Roles: no `Launchpad Deployer …`.
7. **Next day.** Cost analysis shows nothing after the delete time.
8. **Optional AKS pass** (about $0.23/h: the Standard-tier cluster fee of $0.10/h, one
   `Standard_D2s_v5` node at about $0.10/h, and the load balancer and public IP; about $0.50 for
   2 hours). Repeat with `aks`. Confirm the `MC_` group goes with the cluster. If it
   does not, the dashboard must show it as a manual billable leftover, and the script must delete it.

Write the observed timings, the fields and every surprise into this page and `plan/README.md`, and
fix the scripts or ports in the same PR. Only after both rehearsals pass may GCP or Azure teardown
be called verified.
