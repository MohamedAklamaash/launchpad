# Google Cloud, Azure (Beta) and your own Kubernetes (GA) for real

**Read this first.** AWS and bring-your-own Kubernetes are the providers Launchpad has run for real.
Bring-your-own Kubernetes is **GA** (since 2026-12-29): agent mode was run end to end on a real cluster (connect, in-cluster build, deploy, URL, logs, redeploy, rollback, delete, Delete everything, customer verifier certificate); direct mode against a public API server is proven on kind in CI only. Real clusters stay operator opt-in (`byo` in `REAL_PROVISIONING_PROVIDERS` on both Django services).
Google Cloud and Azure are **Beta** (live, real-capable, not yet verified on a real account):
- every real path below is tested against stubbed clouds (recorded request shapes, a stubbed `gcloud`
  and `az`, `terraform validate` in CI);
- none of them has run against a real Google Cloud project or Azure tenant.

The first customer to turn one on is the first real run. Expect rough edges, and use a dedicated
project or resource group.

## What "real" means per provider

| | Google Cloud | Azure | Your Kubernetes |
|---|---|---|---|
| How Launchpad reaches the account | **Keyless only.** Workload Identity Federation: a pool `launchpad`, one OIDC provider per infrastructure pinned to `assertion.sub == 'infra:<id>'`, impersonating `launchpad-deployer` (`docs/ONBOARDING_GCP.md`) | **Keyless by default.** A federated identity credential on the customer's app registration (issuer = Launchpad, subject `infra:<id>`, audience `api://AzureADTokenExchange`). Launchpad's multi-tenant app (consent) and a sealed client secret remain behind `AZURE_DEFAULT_TRUST_MODE` (`docs/ONBOARDING_AZURE.md`) | A namespace-scoped ServiceAccount token, sealed with AES-256-GCM (`docs/ONBOARDING_KUBERNETES.md`) |
| What Launchpad stores | Project id/number, provider name, bucket name: no credential | Tenant, subscription, resource group, app id: no credential (keyless) | The sealed token |
| Terraform state | `lp-tfstate-<hash>` GCS bucket the script creates in the customer's project | A storage account Launchpad creates in the customer's resource group | none (no Terraform) |
| Provisioning | `infra/gcp` layout through `LayoutProvisioner` (VPC, GKE Autopilot or Cloud Run, Artifact Registry, Cloud SQL / Memorystore) | `infra/azure` layout (VNet, AKS or Container Apps, ACR, flexible servers / Redis) | a connection check |
| Deploys | GKE: the cloud-neutral Kubernetes deployer with brokered cluster access. Cloud Run: allowlisted runtime operations | AKS: the Kubernetes deployer. Container Apps: allowlisted runtime operations | the Kubernetes deployer |
| Destroy / Nuke | `terraform destroy` with the same brokered credentials (nothing is auto-destroyed after a failed apply) | same | removes Launchpad's objects from the namespace |
| Docker-host VMs (`gce`, `azure_vm`) | **Refused**: no real VM runtime exists | **Refused** | n/a |

Short-lived credentials only:
- Launchpad signs 5-minute OIDC tokens (`api/services/oidc_issuer.py`).
- A Terraform run reads fresh ones from a loopback endpoint inside the worker
  (`api/services/oidc_token_server.py`), through Google's `external_account` credential or
  azurerm's `ARM_OIDC_REQUEST_URL`.

## Turning it on (operator)

Both Django services read the same list. With Launchpad's OIDC issuer already configured (RUNBOOK
§4g), add to **both** `deploy/ec2/env/infrastructure.env` and `deploy/ec2/env/application.env`:

```
REAL_PROVISIONING_PROVIDERS=gcp,azure,byo
```

and to `infrastructure.env` only (optional; this is the default):

```
AZURE_DEFAULT_TRUST_MODE=web_identity
```

`PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` must be set, which it already is on a generated host. Then:
- `check-env.sh` refuses unknown ids, lists that differ between the two files, and `gcp` without
  `LAUNCHPAD_OIDC_*`;
- `GET /api/infrastructures/capabilities` lists each listed provider as `available: true`, and the
  wizard offers it.

Leave `VM_ENABLED` unset.

**Rollback:** remove the provider from both lists. New infrastructures of that provider are then
refused; existing ones stop provisioning and deploying, and their resources stay in the customer's
account.

**Script ref.** Customers run the onboarding scripts at `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF`. Move it past
these changes in the same release: keyless Azure (#384), GCP policy v4–v6 (keyless, Cloud Build, Secret
Manager), Azure policy v3 (Key Vault, state storage, the role-assignment condition). Otherwise new GCP
and Azure connections get the old scripts, and the stale-policy flag never clears.

**Grants for a first real apply.** GCP v6 and Azure v3 carry every grant the Terraform modules need, as
far as the code shows (`infra/{gcp,azure}/README.md`). Azure's role may create role assignments, but an
ABAC condition on Launchpad's own assignment limits that to AcrPull and Network Contributor. Both still
need a real run to confirm.

### Your own Kubernetes cluster (byo)

- `REAL_PROVISIONING_PROVIDERS` includes `byo` (both Django services) and `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` is set.
- **Agent mode** needs the agent image to be pullable by customer clusters: `launchpad-k8s-agent` on Docker
  Hub (published by `publish.yml`) must be **public**, or set `BYO_AGENT_IMAGE` on infrastructure-service to a
  mirror. As of 2026-12-17 the Docker Hub repository exists but is private (anonymous pull is refused).
- Agent tuning on infrastructure-service: `BYO_AGENT_POLL_WAIT_SECONDS` (default 8, must stay under the
  gateway's 10 s proxy timeout), `BYO_AGENT_COMMAND_TIMEOUT_SECONDS` (60), `BYO_AGENT_OFFLINE_AFTER_SECONDS` (90),
  `BYO_AGENT_CONNECT_WAIT_SECONDS` (300). Each poll holds a gunicorn worker for up to the poll wait and each
  relayed call holds one until the agent answers: a handful of agent-mode clusters is fine on sync workers;
  dozens need a threaded worker class.
- **In-cluster builds** on application-service: `BUILD_CONTEXT_PUBLIC_URL` (default `PUBLIC_GATEWAY_URL/api`),
  and for air-gapped clusters `BUILDKIT_IMAGE` / `BUILD_FETCH_IMAGE` pointing at mirrors the cluster can pull.
- BYO policy v4 (batch/jobs create, metrics.k8s.io reads) needs the `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump in
  the same release, like every policy bump.
- Agent mode ran end to end on a real cluster on 2026-12-28; direct mode (Launchpad dials a public API server) is proven
  on kind in CI only; see `plan/F11-byo-onprem-kubernetes.md`.

## Image builds

Images build in the customer's own account through the `BuildBackend` registry
(`application-service/api/builds/`):
- **AWS:** CodeBuild.
- **Google Cloud:** Cloud Build (policy v5).
  - Builds run as `launchpad-builder`, which can only write logs, read the 1-day source bucket and
    push to the infrastructure's repository.
  - application-service uploads the source with a token downscoped to that one object.
- **Azure:** ACR Tasks on the infrastructure's own registry. The source goes to a one-blob SAS URL.
- Both use `BrokeredBuilder` (`api/builds/brokered.py`) through allowlisted build operations in
  `runtime_operations.json`, so application-service holds no Google or Azure credential.
- An infrastructure gets its builder after its next Terraform run at a policy that grants it. The
  GCP *Refresh policy* command adds the builder account and bucket.
- Bring-your-own Kubernetes builds still need the legacy platform builder.
- Mock-verified only.

## First real run checklist

Do this with a throwaway project or subscription, and with the owner watching the cost:

1. Create the infrastructure in the dashboard and copy the setup command.
2. Run it in Cloud Shell. Check the preflight output, then the objects it lists: pool, provider and
   state bucket on GCP; app registration and federated credential on Azure.
3. Confirm the callback succeeds. A `federation_pending` answer means "wait a minute and re-run".
4. Watch provisioning. On failure nothing is rolled back: the error names the step, and the
   resources stay until you destroy.
5. Deploy the sample app (`docs/REAL_RUN.md`) and open its URL.
6. Destroy the infrastructure, then run the Disconnect command (GCP: `--undo`; Azure:
   `az ad app delete`).
7. Record what worked and what did not in `plan/README.md`. Only then may any doc call a path
   "verified".
