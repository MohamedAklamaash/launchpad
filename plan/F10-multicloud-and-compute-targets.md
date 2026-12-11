# F10 — Multi-cloud and compute targets (GCP, Azure, generic Kubernetes, EC2)

**Status:** planned, needs owner decisions · **Depends on:** nothing to start package 0 ·
**Blocked by:** owner decisions 1–3 below for packages 3, 7–9 and 1b.

Claims are tagged: **V** verified in code on `main` at `f4c1b7f`; **A** assumed; **R** vendor
fact from the cited page; **U** unconfirmed. Code references name files and symbols, not
line numbers, which drift. Re-verify against `main` before starting any package (rule 1 in
`README.md`).

## Owner decisions

These need the owner. Everything else below is decided with the reasoning, and is reversible.

1. **Azure trust model.** Option 1 is a Launchpad-hosted OIDC issuer: a new signing key,
   whose compromise spans every Azure tenant. Option 2 is a multi-tenant app with a platform
   certificate. Who holds the key and rotates it? Default if unanswered: option 1, with a
   KMS-held key and tokens of at most 5 minutes. Blocks packages 7–9.
   **Decided (orchestrator, on this plan's recommendation, 2026-12-11): option 2.** One multi-tenant
   Entra app registered by Launchpad. The customer admin consents, then grants a custom role scoped to
   one resource group. Launchpad authenticates with a platform **certificate** and stores no
   per-customer secret. Shipped mock-verified in #335 and #336, with the dashboard step in the
   follow-up PR:
   - The key is held in memory only, from a sealed PEM or a 0600 `file:` (for example a Key Vault
     download). Terraform gets a single-tenant client assertion of at most 1h (`ARM_OIDC_TOKEN`),
     never the key.
   - The admin-consent `state` is `<infra id>.<nonce>`, single-use, stored hashed.
   - The consent redirect is unsigned, so it is only a hint. The authorization proof is the
     customer-written resource-group tag `launchpad-infra-<id>`, which Launchpad's role cannot write.
     It is checked before every real use of the app. This closed a cross-tenant confused-deputy
     finding from the security pre-review.
   - Both trust modes coexist (`provider_identity.trust_mode`). `AZURE_DEFAULT_TRUST_MODE` picks the
     default once the app is configured. The Refresh command in consent mode migrates a
     client-secret infrastructure and drops its secret.
   - Operator setup: `deploy/ec2/RUNBOOK.md` §4e.
   - Customer doc and real-tenant checklist: `docs/ONBOARDING_AZURE.md`.
   - Residual risk: one certificate spans every consented tenant, bounded per tenant by the role and
     the tag. Rotation is in RUNBOOK §4e.
2. **Real GCP project and Azure subscription for validation.** When, and who funds them?
   Without them, GCP and Azure ship "mock-verified" with a `REAL-GCP/AZURE-VALIDATION.md`
   checklist, the same as AWS did.
3. **Storing customer kubeconfigs.** Is that acceptable as a product, or only cloud-managed
   clusters with no static credential? Answering no kills package 3 (BYO k8s) only. Package 2
   still ships, tested on kind, and GKE becomes the first new target.
   **Decided (owner, 2026-12-11): yes, sealed at rest.** Package 3 shipped in #327/#328. It stores
   a namespace-scoped ServiceAccount token, not a kubeconfig, sealed with AES-256-GCM under
   `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS`. Real clusters are opt-in via `byo` in
   `REAL_PROVISIONING_PROVIDERS`, the same knob as the other Preview real paths, rather than a
   separate `K8S_BYO_ENABLED`. See `docs/ONBOARDING_KUBERNETES.md`.
4. **Widening the platform DNS writer's policy.** It may change only `CNAME` records today
   (`infra/platform-dns/main.tf`, condition on `route53:ChangeResourceRecordSetsRecordTypes`).
   GCP/Azure load balancers often return IPs, which need `A` records (A). ACME DNS-01 needs
   `TXT` records unless `_acme-challenge` is CNAME-delegated. Either way it is a platform-dns
   `terraform apply` in the DNS account, plus re-running that README's guard tests. Blocks
   packages 1 and 1b.
   **Superseded (owner direction, 2026-12-11; #340, #344, #347).** App URLs, DNS and TLS moved
   into the customer's account: the platform zone and writer are a legacy flag-gated path, off
   by default, so nothing widens their policy. Records now go into the customer's own DNS zone
   (AWS: Route53, CNAME/TXT/A/AAAA, policy v12) and certificates into the customer's own
   certificate service; see `docs/APP_URLS_AND_DOMAINS.md`. Packages 1 and 1b below are replaced
   by per-provider `customer_dns()` / CDN adapter hooks.
5. **Script refs.** One `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` for all three onboarding scripts,
   or one per script?
6. **Ordering of the deploy-failure explainer** (package 12). Before or after GCP? It is
   independent of multi-cloud.

## Summary

Go multi-cloud through Kubernetes, not through per-cloud ECS analogues.

1. Put a provider/runtime port behind the AWS code, with AWS behaviour byte-identical.
2. Ship **BYO-kubeconfig k8s**: cloud-neutral and testable on kind.
3. Then **GKE Autopilot via Workload Identity Federation**.
4. Then **AKS Automatic**.

Keep the single platform builder on AWS and mint a push token per cloud. Defer EC2-as-VM,
Cloud Run and Container Apps. The only in-product agent is a read-only deploy-failure
explainer over redacted logs. No agent-generated IaC goes into customer accounts.

## Goals

- Onboard a GCP project or Azure subscription without handing Launchpad a long-lived key,
  with a per-infra binding equivalent to `ExternalId`.
- One deploy, rollback and logs path for every Kubernetes target (EKS, GKE, AKS, BYO).
- AWS behaviour and `policy.json` versioning stay unchanged while the port lands, guarded by
  golden tests.
- Every package can be done by one worker in its own worktree, with a CI gate that needs no
  cloud account.

## Non-goals (not yet)

- **EC2 as a plain VM.** It needs a host agent or SSM and a per-host edge, and reuses
  nothing. If demand appears, do "EC2 + k3s" as a BYO-k8s flavour (A).
- **Cloud Run and Container Apps** (the ECS analogues). Both support sidecars and custom
  domains (R: docs.cloud.google.com/run/docs/deploying;
  learn.microsoft.com/en-us/azure/container-apps/containers). But Cloud Run domain mapping is
  preview and not for production (R: docs.cloud.google.com/run/docs/mapping-custom-domains),
  and each would be a second runtime adapter. After k8s.
- Per-cloud builders.
- Managed databases and cost parity on GCP/Azure. On GCP, cost would come from the BigQuery
  billing export only (A).
- LLM-generated Terraform run under customer credentials.

## Context and constraints: AWS coupling inventory (all V)

| Area | Provider-specific | Generic |
|---|---|---|
| Auth | `infrastructure-service/api/cloud_providers/aws/{authenticate,iam_precheck,platform_principal}.py`, `iam_policy/`; `application-service/aws/session.py`; `shared/k8s/token.py` (`mint_eks_token`) hardcodes `sts.{region}.amazonaws.com`; `InfrastructureService.create_infrastructure` raises "Only AWS is currently supported as a cloud provider." although `shared/enums/cloud_provider.py` already lists `gcp` and `azure` | onboarding token, `ScriptApiKey`, orgs/RBAC |
| Provisioning | `terraform_worker.py` (`_ensure_backend`: S3 + DynamoDB state), `terraform_config.py` (`_generate_config_ecs` / `_generate_config_eks`, f-string HCL; split out of the worker in #208), `nuke_worker.py`, `eks_bootstrap.py`, `eks_teardown.py`, `infra/aws/modules/*` | `infra_queue.py`, lock/reaper, `log_redaction.py` |
| Env outputs | `Environment` columns are ECS/ALB-named: `cluster_arn`, `alb_arn`, `alb_dns`, `alb_security_group_id`, `target_group_arn`, `ecr_repository_url`, `ecs_task_execution_role_arn`, `https_listener_arn`, `eks_ingress_tls_*`. The `environment.updated` event goes from `publish_environment_updated` in `messaging/producer/producer.py` to `application-service/api/messaging/consumers/environment.py` | event bus, mirror tables |
| Runtime | `aws/{ecs,alb,ecr,eks,container_config}.py`, `application_deployment_service.py`, `deployment_eks.py`. `api/k8s/deployer.py` is **not** cloud-neutral: the elbv2 lookup `_find_group_alb_arn`, the `alb.ingress.kubernetes.io/*` annotations, and the EKS bearer from `mint_eks_token` | `Deployment` history, queue, lock, rollback machine |
| Builder | `aws/platform_builder.py` (Kaniko on platform Fargate; source and docker `config.json` from S3), `platform_builder_credentials.py` (scoped ECR push), `infra/platform-builder/` | `github_source.py`, build-log access |
| Logs, metrics, cost | `runtime_logs_service.py` (CloudWatch and k8s pod logs), `app_metrics_service.py`, `build_logs_service.py`, `cost_service.py` (Cost Explorer), `shared/errors/deploy_errors.py` (botocore and k8s only) | redaction, budget |
| DNS/TLS | `platform_dns/route53_client.py` (platform-owned, stays). `platform_dns/desired_state.py` emits **only CNAMEs**: edge to `alb_dns`, the wildcard, and the ACM `validation` record. The writer's IAM policy also allows only `CNAME` (owner decision 4). The per-infra cert is ACM, DNS-validated through that record (`cert_bootstrap.py`). `custom_domain_*` are ACM/ALB | `dns_label`, ledger, converge |
| Compliance | `evidence_pack.py` (IAM live diff), `exit_export.py`, `cfn_onboarding.py` | report framing |
| UX/CI | `create_aws_role.sh`; frontend `lib/{onboarding-scripts,onboarding-cloudformation,iam-policy-summary}.ts`; `infrastructures/new/page.tsx` hardcodes `cloud_provider: 'aws'`; `api/views/capabilities.py` lists `compute_types` only. CI jobs `check-iam-policy`, `test-onboarding-script`, `check-cfn-template`, `check-terraform` are AWS-only | wizard shell, `/capabilities` |

Constraints:
- **`README.md` rules:** re-verify against `main`; run a security pre-review per slice.
- **Script-ref coupling:** a policy version bump needs a `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump.
- **Naming:** the UUIDv7-prefix ban applies to new resource names (`CLAUDE.md`).
- **Production guard (#217):** with `DEPLOY_ENV=production`, mock paths are a startup error
  and `is_mock` rows are refused. Every new provider's mock and fake seams must sit behind
  the same `shared/mode.py` checks. Its platform credentials must join the
  placeholder-detection lists (`PLATFORM_AWS_ENV_VARS` in each service, `check-env.sh`,
  `set-real-mode.sh`).
- **AWS emulator lane:** Floci is on `main` since #207 (`docs/LOCAL_AWS_EMULATOR.md`,
  `deploy/ec2/floci/`). There is no GCP or Azure equivalent (see Risks).

Critical paths: trust establishment (a new credential class), builder push credentials,
and the DNS writer.

## Options considered

### Architecture

**A. An `if provider` branch at every existing site.** Rejected as unbounded: `compute_type`,
`EKS` and `eks` alone match about 530 lines outside tests and migrations.

**B. Ports (chosen).** `api/cloud_providers/<p>/` implements these ports:
- `CredentialBroker`
- `Provisioner`: Terraform root generator and state backend (GCS / Azure Blob)
- `Registry`: push credential to docker `config.json`
- `Edge`: load balancer or ingress, plus TLS readiness
- `CostReader`
- `EvidenceExporter`
- `Teardown`

application-service gets a `Runtime` port with two implementations: `ecs`, and one `k8s`
parameterised by cluster access and ingress flavour.

Terraform keeps the durable account-level resources (network, cluster, registry, IAM); the
SDK does per-app runtime and polling. (Superseded: DNS and TLS are in the customer's account,
`docs/APP_URLS_AND_DOMAINS.md`; the platform DNS writer is legacy, see owner decision 4.)

**C. A Crossplane or Pulumi rewrite.** Rejected: it discards verified Terraform plus the
lock and redaction machinery.

### Auth per cloud

The question that decides it: does the mechanism add a long-lived platform credential or a
new token issuer?

| Cloud | Mechanism | Per-infra binding | New platform secret | Script | Caveats |
|---|---|---|---|---|---|
| AWS | AssumeRole + ExternalId | infra id | none (existing keys) | `create_aws_role.sh` | — |
| GCP | WIF pool + **AWS provider** in the customer project; deployer SA; `roles/iam.workloadIdentityUser` on `principalSet://…/attribute.session/launchpad-<infra>` (R: docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds) | platform assumes its own `LaunchpadGcpBroker` role with `RoleSessionName=launchpad-<infra>`; an attribute condition pins platform account and role (A: inferred pattern) | none | `create_gcp_identity.sh`: pool, provider, SA, bindings, callback with project number | pool in the customer project U; tokens ≤1h by default (R); no ExternalId field, the condition *is* the binding |
| Azure, option 1 | customer app registration + **federated identity credential** trusting a **Launchpad-hosted OIDC issuer**, `sub=infra:<id>`, aud `api://AzureADTokenExchange` (R: learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-create-trust) | exact `sub` | **signing key**; compromise spans every Azure tenant | `create_azure_identity.sh`: app, FIC, SP, custom role at RG scope | RS256 only, ≤20 FICs per app, minutes to propagate (R) |
| Azure, option 2 (**chosen**) | multi-tenant app + admin consent + customer RBAC (R: learn.microsoft.com/en-us/entra/identity-platform/howto-convert-app-to-be-multi-tenant) | tenant id | platform client certificate | consent URL + `az role assignment create` | consent creates the SP, not RBAC; keyless cross-tenant U |
| Azure Lighthouse | MSP delegated management (R: learn.microsoft.com/en-us/azure/lighthouse/overview) | — | — | ARM template | wrong shape for self-serve |

Least privilege, as a starting point:
- **GCP:** project-scoped `container.admin`, `artifactregistry.writer`, `compute.networkAdmin`,
  `iam.serviceAccountUser`, `logging.viewer`, `monitoring.viewer`.
- **Azure:** a custom role at resource-group scope over `Microsoft.ContainerService/*`,
  `ContainerRegistry/*`, `Network/*`, `Resources/deployments/*` and `Insights/*/read`.

Both become `policies/{gcp,azure}.json` under the existing content-hash versioning (A).

### Compute matrix

| Target | Reuses | New | v1 |
|---|---|---|---|
| ECS, EKS | all | — | keep |
| **BYO k8s** | `k8s/deployer.py` minus ALB | `ingressClassName` flavour; hostname from `Ingress.status.loadBalancer` (CNAME or A); **kubeconfig at rest** (owner decision 3), stored with the same envelope pattern as `Application.envs` (`EncryptedJSONField`, Fernet, since H1/#94); TLS from package 1b; no Terraform | first |
| **GKE Autopilot** (R: docs.cloud.google.com/kubernetes-engine/docs/concepts/choose-cluster-mode) | k8s runtime | WIF broker; Terraform VPC/Autopilot/Artifact Registry/GCS state; GKE bearer; GCE or nginx ingress | second |
| **AKS Automatic**, GA per Microsoft, 2025-09 (R: techcommunity.microsoft.com/blog/linuxandopensourceblog/aks-automatic-with-azure-linux/4454284; learn.microsoft.com/en-us/azure/aks/intro-aks-automatic) | k8s runtime | Azure broker; Terraform RG/VNet/AKS/ACR/Blob state; AAD bearer; app-routing ingress | third |
| EC2 VM, Cloud Run, Container Apps | builder only | see Non-goals | no |

### Builder

**Superseded 2026-12-11 (owner direction): builds run in the customer's account.** Launchpad
keeps no AWS account of its own, so option B is now the decision. AWS shipped first: a
CodeBuild project per infrastructure from `infra/aws/modules/build`, gated on policy v11,
behind the `BuildBackend` port in application-service `api/builds/` (`build_service` in
`shared/cloud_catalog.py` picks the adapter). Cloud Build and ACR Tasks plug in as adapters
plus a builder module. Option A survives only as `LEGACY_PLATFORM_BUILDER_ENABLED` (off). The
quota risk below is real: a new account's CodeBuild concurrency can be 0 or 1, and the
build error names the Service Quotas fix. The original analysis follows.

**A. Keep Kaniko on platform Fargate (was chosen).** The only per-cloud change is one
`Registry.mint_push_credential`, feeding the existing `config.json` seam.
- **Artifact Registry:** `oauth2accesstoken`, 60-minute token (R:
  docs.cloud.google.com/artifact-registry/docs/docker/authentication). Pushing with a
  federated token is U.
- **ACR:** `az acr login --expose-token`, 3-hour access token, username `00000000-…` (R:
  learn.microsoft.com/en-us/azure/container-registry/container-registry-authentication).
- **Cost:** AWS egress for every image pushed to GCP or Azure (A).

**B. Cloud Build or ACR Tasks.** Rejected: it brings back the customer-quota failure that F7
removed.

**C. BuildKit rootless.** The right long-term choice, because upstream Kaniko was archived
on 2025-06-03 (R: github.com/GoogleContainerTools/kaniko). The Chainguard fork F7 mirrors is
maintenance-only and publishes no images (R: github.com/chainguard-dev/kaniko). This is a
separate ticket (package 10), independent of multi-cloud.

## Decision

- **Architecture:** option B (ports).
- **Builder:** option A, plus a Kaniko-to-BuildKit ticket.
- **Kubernetes-generic goes first** for three reasons:
  - it has the only free, faithful CI gate (kind);
  - it forces the ALB removal that GKE and AKS both need;
  - it surfaces the kubeconfig-at-rest question early.
- **GCP before Azure:** GCP adds no platform credential.
- **Not EC2:** it reuses nothing.
- **Azure auth** is owner decision 1: option 2, a multi-tenant app with a platform certificate (decided 2026-12-11).

## Risks and mitigations

- **New credential class** (issuer key or client certificate): KMS-held, rotated, per-infra
  subject, an alert on mint volume, and a mandatory security pre-review.
- **Kubeconfig at rest:** an encrypted column like `Application.envs`
  (`EncryptedJSONField`), never in `metadata`. Its key list rotates the same way as
  `APP_ENVS_ENCRYPTION_KEYS`.
- **`environment.updated` schema change:** add `schema_version` and `runtime_outputs`. The
  consumer accepts both v3 and v4. Keep the `ALL_FIELDS` assertion in
  `infrastructure-service/api/tests/test_aws_fixtures.py` for v3.
- **Owner decision 3 can kill package 3 only:** package 2 still ships on kind, and GKE
  becomes the first new target.
- **DNS A records:** the record type becomes part of the ledger identity (already a column,
  `PlatformDnsRecord.record_type`, and part of its unique constraint). Teardown is unchanged.
  The writer's IAM policy needs owner decision 4 first.
- **No GCP or Azure control-plane emulators.** Google's emulators cover only Firestore and
  Spanner (R: docs.cloud.google.com/sdk/gcloud/reference/emulators). Azurite covers only
  Blob, Queue and Table (R: learn.microsoft.com/en-us/azure/storage/common/storage-use-azurite).
  Use recorded-response fakes, `is_mock`, and `REAL-GCP/AZURE-VALIDATION.md`.
- **AWS emulator:** LocalStack's free tier dropped ECS, ECR and IAM enforcement (R:
  docs.localstack.cloud/aws/licensing/). Floci (#207) stays the AWS lane.
- **Egress cost and latency:** a per-infra `customer_call_budget`, and a metric
  `builder_push_bytes{provider}`.
- **Rollback:** `GCP_ENABLED`, `AZURE_ENABLED` and `K8S_BYO_ENABLED` flags, shaped like
  `EKS_ENABLED`. Migrations add nullable columns only, and AWS rows are untouched.

## Execution plan

WD = one worker session. For calibration, F7 took about 8 PRs and F9 about 13 tickets.

| # | Package | Deps | Gate | WD |
|---|---|---|---|---|
| 0 | Ports plus AWS adapters behind them, zero behaviour change. Adds `Environment.runtime_outputs` (JSON), `environment.updated` v4, `Infrastructure.provider_identity` (JSON) + `region`. `/capabilities` becomes providers × compute. The generator writes `policies/<provider>.json`, with `required_version_for(provider, compute_type)` | — | golden HCL plus ECS/EKS deploy fixtures byte-identical | 6–8 |
| 1 | ~~DNS A-record support~~ (superseded: customer-account DNS, decision 4); provider-neutral `deploy_errors.py` | 0 | ledger tests | 2 |
| 1b | **Superseded** (decision 4): TLS comes from the customer's own CDN/certificate service. Original text: TLS for k8s targets: platform-side ACME DNS-01 through the existing zone writer (today's ACM validation record, generalised), cert pushed as a k8s Secret and rotated. Covers the per-infra wildcard and F1b custom domains; cloud-managed certs optional later | 1, 2, owner decision 4 | kind + pebble ACME server | 5 |
| 2 | k8s runtime generalisation: ingress flavour, hostname from Ingress status, pluggable bearer | 0 | **kind in CI** deploying sidecar + app | 5–7 |
| 3 | BYO onboarding: encrypted kubeconfig, connectivity probe, frontend provider step | 1b, 2, owner decision 3 | kind E2E; pre-review | 5 |
| 4 | GCP broker (WIF), `create_gcp_identity.sh` with a stubbed-`gcloud` test (like `test_multi_infra_trust_policy.sh`), `policies/gcp.json` | 0 | fakes; REAL-GCP list | 5 |
| 5 | GCP Terraform, GKE token, AR push credential. Destroy is `terraform destroy` plus a minimal sweeper; nuke parity with `nuke_worker.py` is deferred | 1b, 2, 4 | `terraform validate` job | 7–9 |
| 6 | GCP logs, metrics, evidence and exit, minimal | 5 | fakes | 4 |
| 7 | Azure broker per owner decision 1 (issuer: JWKS in auth-service, KMS key); `create_azure_identity.sh`; `policies/azure.json` | 0, owner decision 1 | fakes; pre-review | 6–8 |
| 8 | Azure Terraform, AAD token, ACR push; same destroy scope as 5 | 1b, 2, 7 | validate job | 7–9 |
| 9 | Azure logs, metrics, evidence and exit, minimal | 8 | fakes | 4 |
| 10 | Kaniko to BuildKit rootless image | — | real-AWS build | 3 |
| 11 | Frontend: provider wizard, regions, snippets, per-provider stale flag, `/security` summaries | 0, 3, 4, 7 | typecheck + policy-summary version test | 5 |
| 12 | Deploy-failure explainer: read-only, input is post-redaction, holds no credentials. Golden set from `deploy_errors.py` and build-log fixtures. Output is a diagnosis plus a proposed Dockerfile/port/env patch for a human to apply | 1, owner decision 6 | eval pass rate | 4 |

Parallelism:
- **After 0:** packages 1, 2, 4, 7 and 10 in parallel worktrees.
- **1b** after 1 and 2.
- **5 and 8** after 1b.
- **3, 6, 9 and 11** trail.

Total: roughly 65–80 WD, plus real-account validation. Every package ships with:
- a flag;
- nullable migrations;
- the metrics `provider_auth_mint_total{provider,result}` and
  `deploy_duration_seconds{provider,runtime}`;
- redacted logs only.

**Sequencing:**
1. Package 0.
2. Packages 1 and 2.
3. Package 1b.
4. Package 3: ship BYO k8s.
5. Packages 4, 5 and 6: ship GCP.
6. Packages 7, 8 and 9: ship Azure.

Package 11 runs continuously. Packages 10 and 12 are opportunistic.

## VM compute kind (Docker host): interface between lp-mc-infra and lp-mc-refresh

Owner request 2026-12-10: a plain Docker host per provider, added as one more registry entry,
mock-verified and generic. This revises the "EC2 as a plain VM" non-goal: it ships as Preview,
flag-gated and validate-only like the other non-AWS paths. The split:

| Concern | Owner |
|---|---|
| `shared/cloud_catalog.py` entries, `/capabilities`, demo simulation (`demo_names`, stages), dashboard | lp-mc-refresh |
| Terraform modules, layout data, real (flag-gated) adapters, goldens, CI | lp-mc-infra |
| policy.json grants for the new compute ids (a `version` bump + script ref) | lp-rbac, after both land |

**Registry.** A new kind `vm` (`VM = "vm"` next to `KUBERNETES` and `CONTAINERS`). Compute ids stay
globally unique, because `provider_of_compute` depends on that:

| Provider | Compute id | Label | Terraform module |
|---|---|---|---|
| aws | `ec2` | EC2 (Docker host) | `infra/aws/modules/ec2_docker` |
| gcp | `gce` | Compute Engine (Docker host) | `infra/gcp/modules/gce_docker` |
| azure | `azure_vm` | Azure VM (Docker host) | `infra/azure/modules/vm_docker` |

**Module contract** (the same compute vocabulary as the other modules):
- In: `name`, `region`, `scope`, `labels`, `network_id`, `subnet_id`, `workload_identity`.
- Out: `cluster_id` (the provider's instance id) and `endpoint` (public IP or DNS name).
- Cloud-init installs Docker and a Caddy reverse proxy on 80/443. Caddy reads
  `/etc/launchpad/Caddyfile`; the deploy runtime (a later package) writes routes there.
- No inbound SSH. Operator access: AWS uses SSM Session Manager (`AmazonSSMManagedInstanceCore`);
  GCP uses OS Login plus the serial console; Azure uses Entra ID login plus Run Command.

**Environment row.** Same keys as every other compute type, so simulation and real outputs agree:
- `vpc_id`: network id;
- `cluster_arn`: instance id (`i-…` on AWS, `projects/<p>/zones/<z>/instances/<n>` on GCP,
  the ARM VM id on Azure);
- `alb_dns`: the endpoint (EC2 public DNS, GCE IP, `<name>.<region>.cloudapp.azure.com`);
- `ecr_repository_url`: the registry.

**Databases.** The adapters decide:
- AWS keeps its ecs_fargate-only rule, so `ec2` gets no databases yet.
- GCP and Azure allow their engines on `gce`/`azure_vm` too. The VM reaches them over the same VPC/VNet.

**Rendering.** The renderer picks a layout per compute type
(`adapter.layout_for(compute_type)`). AWS gets a layout that covers only `ec2`, with small
neutral AWS modules for its network, identity and registry roles; ECS/EKS keep the pinned AWS
generator. The real path for any layout compute type is gated by `REAL_PROVISIONING_PROVIDERS`.

**Agreed additions (lp-mc-refresh, on #280):**
1. **Gate:** `VM_ENABLED`, default off, shaped like `EKS_ENABLED`. The adapter's `compute_enabled` is true
   when the flag is on, or in dev/demo mode. Create refuses a disabled compute. The real Terraform path
   is gated separately by `REAL_PROVISIONING_PROVIDERS`.
2. **Runtime selection:** application-service `api/runtimes/registry.py` selects by compute kind first,
   then by provider. `vm` maps to one runtime for every provider:
   - in demo, `VmDemoRuntime` (lp-mc-refresh), which simulates docker pull/run and the Caddy route;
   - later, for real, `VmRuntime(channel)` (lp-mc-infra), which runs docker over SSM / IAP / Run Command.
3. **App URL:** `http://<alb_dns>/<app-slug>`, path-routed by Caddy, until TLS lands. That matches the
   per-app files under `/etc/launchpad/routes/`.
4. **Demo logs, metrics and cost** use the existing mock paths. Nothing in them is provider-specific.

**Not in this step:** deploying apps onto the VM (runtime adapter: docker over SSM / IAP / Run
Command), and nuke parity.

## Corrections to the draft this file came from

The draft was written against `eafad7f`. Re-verified on `main` at `f4c1b7f`:

- **Floci:** the draft said the Floci lane was not on `main`. It is, since #207.
- **`Application.envs`:** the draft called it plaintext and an "unsolved class". It is
  encrypted at rest since H1 (#94), so kubeconfig storage reuses that pattern rather than
  unblocking it.
- **Terraform config generation** moved from `terraform_worker.py` to `terraform_config.py`
  (#208). The draft's line counts and line numbers were stale and are replaced by symbol
  names.
- **Missing dependency:** the draft's A-record and ACME DNS-01 packages did not account for
  the DNS writer's CNAME-only IAM policy. That is now owner decision 4.
- **Grep count:** the "about 470 `compute_type`/EKS grep hits" figure is about 530 at this
  revision.
