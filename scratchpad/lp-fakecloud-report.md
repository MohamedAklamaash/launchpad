# lp-fakecloud report (2026-12-29)

Worker: lp-fakecloud. Owner decisions A–D from 2026-12-29. Nothing here ran against a billed cloud account;
the only real cloud calls were free, read-only or IAM-only checks on the owner's GCP project `gkm-solutions`
(section 3), all cleaned up.

## 1. What landed

| PR | Scope | State |
|---|---|---|
| #467 `lp-fakecloud-byo-ga` (merged) | **A.** Bring-your-own Kubernetes Beta → GA in the catalog and everything derived; real clusters stay operator opt-in (`requires_operator_opt_in` on the adapter, honoured by base `available()`); wording everywhere: agent mode proven on a real cluster (2026-12-28), direct mode proven on kind only | merged 2026-12-29 after a fully green CI (the kind lane needed one re-run for the known shutdown race) |
| #478 `lp-fakecloud` | **B.** Endpoint seam, fake GCP and Azure control planes, 31 end-to-end HTTP tests + 7 `terraform validate` cases (38 marked `fakecloud`), GCP/Azure failure hints, production guard, CI job `test-fakecloud`, `docs/FAKE_CLOUDS.md`, this report | open; CI running |

### A: BYO to GA, one decision flagged

Base `available()` returned True for any GA provider, while BYO's real path stays behind `byo` in
`REAL_PROVISIONING_PROVIDERS`. Flipping the label alone would have offered BYO on a production host that
never turned real clusters on, accepted the callback, then refused provisioning. The PR keeps the opt-in
through one generic adapter attribute. Making BYO always-on like AWS (startup requires credential keys
unconditionally in production, `check-env.sh`, application-service runtime selection, the `byo_disabled`
hint) is a separate small PR for after the release.

### B: the fake-cloud suite

Design: `api/cloud_providers/<provider>/endpoints.json` names every control-plane host (data);
`api/cloud_providers/endpoints.py` resolves them; `CLOUD_API_ENDPOINT_URL_<PROVIDER>` points one provider
at one local server that serves every service under `<override>/<service>`. No provider branch outside
`api/cloud_providers/`; the runtime-operation templates already took `run_base`/`arm_base` from the adapter
and now every literal host (`sts`, `iamcredentials`, `iam`, `storage`, `run`, regional run, `logging`,
`monitoring`, `container`, `compute`, `sqladmin`, `redis`, `artifactregistry`, `secretmanager`,
`cloudbuild`; `login.microsoftonline.com`, `management.azure.com`, `api.loganalytics.io`) goes through the
seam. Production refuses an override at startup (`shared/mode.py`) and in `check-env.sh`, like
`AWS_ENDPOINT_URL`.

`deployment-services/fakecloud/` (importable from both services like `shared/`):
- `gcp.py`: STS token exchange that **verifies Launchpad's signed JWT against the issuer's JWKS**, checks
  the audience is the provider's resource name and the subject matches the provider's
  `attributeCondition`; IAM Credentials impersonation gated on the federated principal; the pool's
  provider list (paged); Storage bucket owner, object list/delete, downscoped-token upload; Cloud Run
  Admin v2 (PATCH with `allowMissing`/`updateMask`, long-running operations, `setIamPolicy`, DELETE);
  Cloud Logging `entries:list`; Monitoring `timeSeries`; Cloud Run domain mappings; Cloud Build; GKE,
  Compute (global, regional, aggregated), Cloud SQL (PATCH + DELETE), Memorystore, Artifact Registry,
  Secret Manager reads/deletes; Resource Manager and Service Usage reads. Failure switches produce
  Google's shapes with an `ErrorInfo.reason`: `BILLING_DISABLED`, `SERVICE_DISABLED`,
  `RATE_LIMIT_EXCEEDED`, `IAM_PERMISSION_DENIED`.
- `azure.py`: Entra `oauth2/v2.0/token` for client secret **or a client assertion verified against the
  app's federated identity credential (subject, issuer) and the JWKS**; ARM resource groups and tags,
  resources by tag filter, list by type, GET/PUT/PATCH/DELETE with provisioning states, storage account
  and blob container, Container Apps (revisions, fqdn, stop/start, traffic, custom domains), AKS
  `listClusterUserCredential`, ACR Tasks (`listBuildSourceUploadUrl`, blob PUT, `scheduleRun`, runs, log
  SAS, cancel), Monitor metrics, role assignments, Resource Graph; Log Analytics query. Failure switches
  produce ARM's `error.code`: `ReadOnlyDisabledSubscription`, `SubscriptionNotFound`,
  `MissingSubscriptionRegistration`, `QuotaExceeded`, `AuthorizationFailed`.

Real code paths exercised (infrastructure-service, over HTTP, production mode patched on):

| Path | GCP (`test_fakecloud_gcp.py`, 15 tests) | Azure (`test_fakecloud_azure.py`, 16 tests) |
|---|---|---|
| Onboarding callback, keyless | 202; STS saw `infra:<id>`; impersonation; pool listed; bucket owner read. Refusals: provider pinned to another infra (409 `federation_pending`, token not burned), broad provider in the pool, bucket owned by another project, a token minted for another audience rejected by STS | 202 with a client assertion (no secret); the group is read before the token is burned. Refusals: federated credential for another subject (409 `federation_pending` + hint), subscription missing |
| State backend | bucket owner check (part of onboarding and every run) | storage account PUT, readiness poll, `tfstate` container PUT, idempotent on re-run, shared-key access off |
| Runtime operations through `infrastructure_runtime_operation` | deploy (labels, image, `allowUsers` invoker), second deploy, rollback to the first revision, sleep (MANUAL 0), wake, logs filtered to the service, metrics, domain mapping; every call bears the impersonated deployer token | deploy (api-version 2024-03-01, tags, registry identity, 0.5 cpu / 1Gi), second deploy, rollback, stop, start, logs via the environment's workspace with a Log Analytics token, metrics, custom domain |
| In-account builds | downscoped STS token (`storage.objectCreator`, one object), upload, Cloud Build start as `launchpad-builder`, status with digest, logs, cancel | SAS upload URL, blob PUT, `scheduleRun` DockerBuildRequest, run status with digest, log SAS link, cancel |
| Cluster access | (GKE covered by existing stub tests) | AKS user kubeconfig + AKS server-app token |
| Discovery | every section, read-only, deployer token; a disabled API → *unsupported* section, run proceeds | every type in the group, pinned api-versions, read-only; unregistered provider → *unsupported* |
| Teardown + verifier | inventory exact and read-only, sweep deletes the labelled footprint (state objects last), verify clean; denied delete → `AccessRequired`, nothing clean | tagged footprint deleted in dependency order (apps → environment → vnet, state account last), untagged customer vnet untouched, verify clean; disabled subscription → unchecked scopes, never "clean" |
| Failure hints (`shared/errors/hints/{gcp,azure}.json`) | billing disabled, API disabled, quota, permission denied → `gcp_*` hints from the broker's error line | subscription disabled/not found, provider not registered, quota, authorization failed → `azure_*` hints |
| Terraform | `terraform validate` of the rendered root for cloud_run, gke_autopilot, gce (+ postgres, mysql, redis): all pass against google >= 6 | container_apps, aks, azure_vm (+ the three engines): all pass against azurerm >= 4 |

Broker change: `runtime_operations._error_code` now surfaces Google's `ErrorInfo.reason` when present
(`BILLING_DISABLED` instead of a bare `PERMISSION_DENIED`), still never the message body.

CI: job **Fake clouds (GCP, Azure over HTTP)** (`test-fakecloud`) runs `pytest -m fakecloud` with
terraform 1.7.0 and `LAUNCHPAD_FAKECLOUD_TERRAFORM=1`, then lints and imports the fakes standalone.
The same tests also run in the normal `test-python` job (the terraform test skips itself there).

## 2. What the fakes cannot prove

- That Google or Microsoft accept these exact bodies, api-versions and field names. The fakes follow the
  public API docs and mirror documented responses; an undocumented required field, a deprecated
  api-version, or a regional difference shows up only on a real account.
- IAM / Entra propagation delays, organisation policies, real quotas, billing states.
- `terraform apply`: roots validate against the pinned provider schemas; nothing is planned or applied.
  A `terraform plan` against the fakes was not attempted: the google provider would need every
  `*_custom_endpoint` and azurerm `ARM_METADATA_HOSTNAME`, and both call project/subscription APIs the
  fakes would have to grow first. Validate-only is what the owner allowed; plan stays a follow-up.
- The customer scripts against real `gcloud`/`az` (they are tested against stubbed CLIs), and the
  cross-service hop application-service → broker (covered by the existing broker tests; the fakes cover
  the broker → cloud hop).
- Anything about Cloud Run / Container Apps **runtime behaviour** (cold starts, ingress, TLS issuance,
  private VPC egress), build durations, image pulls with the workloads identity.

## 3. What is really free on real GCP / Azure (checked 2026-12-29)

Read-only facts (`gcloud`, the owner's signed-in account):
- `gkm-solutions` (project number 1013397616871): ACTIVE, **billing disabled** (`billingEnabled: false`,
  no billing account). Enabled APIs are the free defaults (storage, logging, monitoring, BigQuery, ...);
  `iam`, `iamcredentials`, `sts`, `run`, `compute`, `container`, `sqladmin`, `artifactregistry`,
  `cloudbuild`, `secretmanager` were **not** enabled. No workload identity pools, no service accounts.
- Azure: `az account list` shows **no enabled subscription** (the only one is disabled). Nothing on Azure
  is free to test for real today; the Azure half rests on the fakes alone.

Free IAM-only check performed (raw gcloud output kept in the worker's local scratchpad, not in the repo;
everything created was deleted in the same run):
- All of these succeeded on the project **with billing still disabled**, so the whole IAM side of
  `create_gcp_service_account.sh` is free: `gcloud services enable iam.googleapis.com
  iamcredentials.googleapis.com sts.googleapis.com cloudresourcemanager.googleapis.com`; `gcloud iam
  workload-identity-pools create lp-fakecloud-pool`; `... providers create-oidc lp-fakecloud-prov
  --issuer-uri https://launchpad.example.test --attribute-mapping google.subject=assertion.sub
  --attribute-condition "assertion.sub == 'infra:<uuid>'"` (Google did not try to fetch the issuer at
  creation; the provider came back ACTIVE with the condition recorded exactly); `gcloud iam
  service-accounts create lp-fakecloud-deployer`; `add-iam-policy-binding ... roles/iam.workloadIdentityUser
  --member principal://iam.googleapis.com/projects/1013397616871/locations/global/workloadIdentityPools/lp-fakecloud-pool/subject/infra:<uuid>`.
  Then provider, pool and service account were deleted; `billingEnabled` is still `false`. **One thing persists:**
  the four API enablements (`iam`, `iamcredentials`, `sts`, `cloudresourcemanager`) stay on in `gkm-solutions`.
  They are free; revert with
  `gcloud services disable iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com cloudresourcemanager.googleapis.com --project gkm-solutions`
  if unwanted. What was **not** tried: `gcloud storage buckets create` (the state bucket; Cloud Storage needs billing) and the STS
  exchange itself (needs a public issuer, below).

Not done, and why: an STS exchange against **our** issuer needs a publicly reachable OIDC issuer whose
signing key we hold. The live host is off limits and its key is not ours to use; a throwaway issuer
means the lp-real-e2e style stack on the test host with the sslip relay (about an hour of setup). That
is the one remaining free proof worth doing for GCP: pool + provider + `launchpad-deployer` on
`gkm-solutions` (free), the real `create_gcp_service_account.sh`, then a real STS exchange and
impersonation. Cloud Run / GKE / Terraform apply remain impossible without billing.

## 4. Recommended status per target

| Target | Today | Recommendation | Why |
|---|---|---|---|
| AWS `ecs_fargate`, `eks` | GA | GA | unchanged |
| BYO `byo_k8s` | GA (#467) | GA, keep the operator opt-in | real-cluster agent-mode run 2026-12-28 + kind lane; direct mode kind-only, said so in docs |
| GCP `cloud_run`, `gke_autopilot` | Beta | **stay Beta** | every onboarding, runtime-operation, build, discovery and teardown path is now proven over HTTP with real tokens (GKE cluster read excepted), but no request has ever reached Google. "Verified on a real account" would be false. Promote after one real run: free IAM/WIF + STS exchange (above), then one billed Cloud Run deploy + teardown (minutes of spend) |
| Azure `container_apps`, `aks` | Beta | **stay Beta** | same reasoning; additionally there is no enabled subscription to even try the free Entra part |
| VM kinds `ec2`, `gce`, `azure_vm` | Preview | **stay Preview** | no real runtime exists (section 5) |

A "Beta, fake-cloud verified" sub-label is not worth a catalog status: the honest sentence is already in
`docs/FAKE_CLOUDS.md` and the status notes; adding a fourth status would touch every status consumer
for a distinction customers cannot act on.

## 5. VM kinds (D): the smallest real runtime, scoped

Today `ec2`/`gce`/`azure_vm` provision a "Docker host" in demo only; the Terraform modules
(`gce_docker`, `vm_docker`, AWS `ec2`) validate but deploys are refused (`VmDemoRuntime` only).

Smallest real design: **one Docker host per infrastructure, reached over the cloud's own command
channel, never over SSH keys Launchpad holds.**
- AWS: SSM `SendCommand` (`AWS-RunShellScript`) to the instance; the role already exists, add
  `ssm:SendCommand`/`GetCommandInvocation` scoped by the `launchpad:infra` tag (policy bump).
- GCP: no SSM equivalent; use the instance metadata `startup-script`/a guest-agent pull: the VM runs a
  tiny agent that polls Launchpad (the same outbound pattern as the BYO `k8s-agent`), so Launchpad never
  dials the VM. Same agent works on Azure (or Azure Run Command, `Microsoft.Compute/virtualMachines/runCommand/action`).
- Recommendation: **reuse the BYO agent model on all three clouds** (one outbound agent image, Ed25519
  signed commands, allowlist = `docker pull/run/stop/rm/logs`, Caddy for the HTTPS URL). One runtime
  (`VmAgentRuntime`) behind `KIND_RUNTIMES[VM]`, no per-provider branch; the image build stays
  in-account (CodeBuild / Cloud Build / ACR Tasks) and the VM pulls with its instance identity.

PR plan (sizes are rough, each lands independently):
1. **VM agent protocol + image** (~600 lines + tests): fork `k8s-agent/` into a Docker-host mode (same
   poll/sign/verify loop, a `docker` executor instead of `kubectl`), publish `launchpad-vm-agent`.
2. **Terraform: install the agent via cloud-init** on the three VM modules (`ec2`, `gce_docker`,
   `vm_docker`): agent token delivered through the existing onboarding callback / cloud-init secret,
   Caddy reverse proxy, firewall 80/443 only. AWS policy bump (+ssm or none if agent-only).
3. **`VmAgentRuntime`** in application-service (`api/runtimes/vm.py`): deploy = pull+run with the
   image the in-account builder produced, rollback = run the previous tag, logs = `docker logs`,
   sleep/wake = stop/start; `KIND_RUNTIMES[VM]` picks it when real. Reuse `BrokeredKubernetesRuntime`'s
   relay path for the agent transport.
4. **Discovery + teardown rows** for the VM, its disk, address and firewall (the GCE custom role with the
   `lp-` condition already exists: #364).
5. **Kind-equivalent lane**: a real VM is the only honest proof; cheapest is one `e2-micro`/`t4g.nano`
   for ~15 minutes per run on the owner's account (cents), gated like the real-run lane, not CI.
Costs: dev time ~4–6 worker-days; cloud spend for proof: under $1 per run on AWS (billing exists),
GCP/Azure impossible until billing. Risks: the agent image must be public (same gap as
`launchpad-k8s-agent`); a single VM has no HA (say so in the chip blurb); cloud-init secrets land in
instance metadata (use the callback to hand the token after boot instead, as the BYO script does).
Status after PR 3 + one real AWS VM run: `ec2` → Beta; `gce`/`azure_vm` stay Preview until their
clouds get billing.

## 6. Remaining gaps found on the way (not fixed here)

- **Serverless app delete does not delete the Cloud Run service / Container App.** `cleanup_application`
  removes Kubernetes `runtime_refs` and ECS pieces only, and `ServerlessRuntime` never writes `runtime_refs`
  (confirmed by grep: zero references in `api/runtimes/serverless.py`); a deleted serverless app keeps running until the
  infrastructure teardown sweep. Small generic fix: a `delete` runtime operation per provider in
  `runtime_operations.json` (Cloud Run `DELETE services/{service}` → operation; Container Apps `DELETE
  containerApps/{service}`) and a `ServerlessRuntime.delete` hook called from cleanup. The fakes already
  serve both deletes.
- `registry_login` (Azure) targets the customer's `*.azurecr.io` host directly; it is not behind the
  seam and not covered by the fakes.
- BYO always-on gating follow-up (section 1).
- `scratchpad/` is new at the repo root; add it to `.gitignore` or keep it as the worker-report folder
  (owner's call).

## 7. Honest summary

- A is done the safe way; one gating decision is explicit in the PR.
- B gives GCP and Azure the strongest free verification available: 31 end-to-end tests over HTTP with
  real signed tokens and every documented failure answer, plus validated Terraform roots, kept green by
  a CI job. It does not and cannot make them "verified on a real account".
- Real GCP without billing can still prove the whole keyless trust path for free; it needs a public
  throwaway issuer (the e2e stack on the test host). Azure cannot be tried at all today.
- The VM kinds need a runtime; the BYO agent model is the smallest honest route; AWS can be proven for
  cents, the other two wait on billing.
