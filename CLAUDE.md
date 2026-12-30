# Launchpad

PaaS that deploys customer applications into the customer's own cloud account. Launchpad needs no
AWS account of its own:
- AWS (GA) reaches `LaunchpadDeploymentRole` keylessly: the role trusts Launchpad's own OIDC issuer
  (`sts:AssumeRoleWithWebIdentity`, `sub=infra:<id>`; `docs/KEYLESS_TRUST.md`). The legacy
  AssumeRole with ExternalId = infrastructure id needs a platform IAM user.
- Images build in the customer's account (CodeBuild).
- App URLs, DNS and TLS live there too (CloudFront, the customer's Route53 zone and ACM;
  `docs/APP_URLS_AND_DOMAINS.md`).
Bring-your-own Kubernetes is **GA** (since 2026-12-29): agent mode was run end to end on a real cluster (connect, in-cluster build, deploy, URL, logs, redeploy, rollback, delete, Delete everything, customer verifier certificate); direct mode against a public API server is proven on kind in CI only. Real clusters stay operator opt-in (`byo` in `REAL_PROVISIONING_PROVIDERS` on both Django services).
Google Cloud and Azure are **Beta** (live, real-capable, not yet verified on a
real account; not GA): simulated end to end on demo
deployments, and real-capable in production when the operator lists them in `REAL_PROVISIONING_PROVIDERS`
(keyless through Launchpad's OIDC issuer; `docs/MULTICLOUD_REAL.md`), but never run against a
real cloud account. Every provider
plugs in through one registry: see *Providers and compute* and `docs/ADDING_A_PROVIDER.md`.

## Services

| Path | Stack | Role |
|---|---|---|
| `gateway-service/` | FastAPI | Public API gateway. Proxies `/api/*` to backend services, injects `X-INTERNAL-TOKEN`, Redis-backed rate limiting. Does NOT verify JWTs — passes `Authorization` through. |
| `deployment-services/infrastructure-service/` | Django/DRF | Customer account onboarding for every provider (`Infrastructure` model, onboarding tokens, the generic callback dispatching to the provider adapter; AWS STS AssumeRole in `api/cloud_providers/aws/authenticate.py`), environment provisioning queue, provider adapters (`api/cloud_providers/`), the runtime/cluster-access broker for Beta targets (`api/views/infrastructure_internal.py`), `GET /api/infrastructures/capabilities`. `Infrastructure.compute_type` picks the compute target from the catalog — set at create, immutable after (see *Providers and compute*). Customer-account Terraform lives in `infra/aws/` *inside this service* (modules: vpc, ecs, ecr, alb, iam, security, secrets, eks); GCP/Azure (Beta) have `infra/gcp/` and `infra/azure/`, one module vocabulary rendered from layout data, validate-only and never applied (off unless `REAL_PROVISIONING_PROVIDERS`; see their READMEs). |
| `deployment-services/application-service/` | Django/DRF | Application CRUD, GitHub webhooks (per-app HMAC secret), images build in the customer's account through the `api/builds/` registry (`aws/codebuild_builder.py`; `api/builds/k8s_buildkit.py` runs a rootless BuildKit Job inside a cluster the customer brings, fed by a single-use context URL; the legacy platform builder `aws/platform_builder.py` + `infra/platform-builder/` only with `LEGACY_PLATFORM_BUILDER_ENABLED`). AWS ECS deploys via `aws/` clients; Kubernetes targets (EKS, BYO, GKE/AKS golden paths) via the cloud-neutral deployer in `api/k8s/`; every other target through `api/runtimes/registry.py` (simulated runtimes on demo, `ServerlessRuntime` for Cloud Run/Container Apps and `BrokeredKubernetesRuntime` for BYO when real, otherwise refused as not enabled). Build/deploy quotas at queue time (`api/services/deploy_quota.py`). Builds without a Dockerfile (Paketo buildpacks through `pack`, AWS CodeBuild only, `Application.build_strategy`) stay dark unless `BUILDPACKS_ENABLED` is set in both Django services; never run in a real CodeBuild project (`docs/BUILDPACKS.md`). Optional install/build/start commands per application (`api/build_commands.py`): the start command is a Procfile entry on buildpacks and a CMD override (argument vector, never a shell Launchpad writes) on Dockerfile images. |
| `deployment-services/shared/` | Python | Cross-service middleware: `middleware/authentication.py` (JWT), `middleware/internal_auth.py` (`X-INTERNAL-TOKEN`), AMQP resilience helpers, the provider/compute catalog (`cloud_catalog.py`), the demo/production guard (`mode.py`), quotas (`ratelimit/quota.py`), the ops metrics endpoint (`metrics/ops.py`), the Kubernetes client (`k8s/`), plain-language failure hints (`errors/failure_hints.py`; ordered regex rules in `errors/hints/<provider>.json` + `common.json`, returned as `failure_hint` beside `error_message` on provisioning logs and app detail; every rule needs `reason`, `next_step` and numbered `steps`, optionally a copy-ready `snippet`, a test enforces it; `explain_failure_or_generic` gives an unmatched error its first error line plus three generic steps and a report reference; the same fix goes to the CLI/MCP status and the `deploy_failure` email). |
| `identity-services/` | pnpm TS monorepo | `services/auth-service` (issues/verifies JWTs), `services/user-service`, `services/notification-service` (email over SMTP with nodemailer; `deploy/ec2` defaults to Resend), `packages/common`. |
| `payment-service/` | Django/DRF | Stripe billing, dormant: Launchpad is free for now and payments are deferred. |
| `launchpad-frontend/` | Next.js (app router) | Dashboard and public pages. Provider registry in `lib/providers/` (one `ProviderAdapter` per provider; components never name a provider); onboarding script URLs in `lib/onboarding-scripts.ts`. Design language: `docs/UI_DESIGN.md`. |
| `cli/` | pnpm TS workspace | Personal-API-token clients: `launchpad-ts` (CLI, bin `launchpad`) and `launchpad-ts-mcp` (MCP server), sharing a private `api-client` bundled at build time. Own lockfile; docs `docs/CLI.md`, `docs/MCP.md`; released by `release-cli.yml` on `cli-v*`/`mcp-v*` tags. |
| `app_scripts/` | bash | Customer-run onboarding scripts: `create_aws_role.sh`, `create_gcp_service_account.sh`, `create_azure_service_principal.sh`, `create_k8s_service_account.sh`, each tested against a stubbed CLI in `app_scripts/tests/`. `create_aws_role.sh` is one idempotent script for both first-time bootstrap and later policy refresh; picks the callback by which credential is injected (the dashboard adds `LAUNCHPAD_MOCK=1` for demo `is_mock` infras to skip AWS entirely; production refuses such runs). Its IAM policy heredoc is **generated** — see *IAM policy source of truth*. |
| `k8s-agent/` | Python | The outbound-only agent a customer installs in a Kubernetes cluster Launchpad cannot dial (BYO agent mode): long-polls infrastructure-service, verifies Ed25519-signed commands against an allowlist derived from `byo/policy.json`, runs them as the `launchpad-deployer` ServiceAccount. Own tests and CI job; published as `launchpad-k8s-agent`. Server side: infrastructure-service `api/cloud_providers/byo/agent.py`, `docs/ONBOARDING_KUBERNETES.md`. |
| `e2e/` | Playwright | Browser regression suite over the DEMO.md path and core journeys on a demo-mode stack (`e2e/README.md`; run with `e2e/stack/run-remote.sh`). Locates elements by role and name: `e2e/SELECTORS.md` is the contract UI PRs must keep. |
| `infra/.docker/` | docker compose | Local dev stack: Postgres, MySQL, Mongo, Redis, RabbitMQ, Prometheus/Grafana. Ports come from `.env`; `docker-compose.override.yml` is applied automatically. |

Customer-account Terraform lives at
`deployment-services/infrastructure-service/infra/{aws,gcp,azure}/`. There is no repo-root `infra/aws/`.

Three trees are the exception — **platform-owned** infrastructure, deliberately outside the
customer tree and not reachable by the provisioning worker's credentials (see each README):
- `infra/platform-dns/` — **legacy**, off unless `LEGACY_PLATFORM_DNS_ENABLED` (RUNBOOK §4f): the old
  platform-owned Route53 zone for app hostnames. App URLs, DNS and TLS now live in the customer account.
- `infra/platform-builder/` — **legacy**, used only with `LEGACY_PLATFORM_BUILDER_ENABLED`: F7's image
  builder (Fargate cluster, Kaniko task, source bucket).
- `infra/platform-templates/` — F8's hosted CloudFormation templates (public-read S3 bucket
  for the onboarding quick-create link).

## Providers and compute

`deployment-services/shared/cloud_catalog.py` is the single catalog; infrastructure-service's
`api/cloud_providers/registry.py` maps each provider to one adapter, application-service's
`api/runtimes/registry.py` to one runtime, and `launchpad-frontend/lib/providers/` to one
`ProviderAdapter`. `test_cloud_provider_ports.py` fails on new provider/compute branches outside
`api/cloud_providers/`. Recipe: `docs/ADDING_A_PROVIDER.md`.

| Provider | Compute ids (kind) | Status and gate |
|---|---|---|
| `aws` | `ecs_fargate` (containers, default), `eks` (kubernetes), `ec2` (vm) | GA; `eks` needs `EKS_ENABLED` (+ `EKS_PUBLIC_ACCESS_CIDRS` outside dev); `ec2` is Beta (needs `VM_ENABLED`; run once on a real account 2026-12-29, not GA) |
| `gcp` | `gke_autopilot`, `cloud_run`, `gce` | Beta (`gce` Preview): demo, or real when `gcp` is in `REAL_PROVISIONING_PROVIDERS` and `LAUNCHPAD_OIDC_*` is set (keyless only: Workload Identity Federation, one provider per infra, `api/cloud_providers/gcp/federation.py`) |
| `azure` | `aks`, `container_apps`, `azure_vm` | Beta (`azure_vm` Preview): demo, or real when `azure` is in `REAL_PROVISIONING_PROVIDERS`; trust `web_identity` (federated credential, default with the issuer), `consent` or `client_secret` (`AZURE_DEFAULT_TRUST_MODE`) |
| `byo` | `byo_k8s` | GA with an operator opt-in (`requires_operator_opt_in`): demo, or real when `byo` is in `REAL_PROVISIONING_PROVIDERS`. Two reachability modes picked by `provider_identity.connect_mode` and served by one `ClusterTransport` port (`byo/transport.py`): **direct** stores a namespace-scoped ServiceAccount token sealed with AES-256-GCM under `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` (`Infrastructure.provider_credential`); **agent** stores no cluster token, only the agent token's hash and a sealed Ed25519 signing key (`byo/agent.py`, `k8s-agent/`). Agent mode proven on a real cluster (2026-12-28); direct mode on kind in CI only |

- VM targets (`ec2`/`gce`/`azure_vm`, "Docker host") need demo mode, or `VM_ENABLED` plus the provider in
  `REAL_PROVISIONING_PROVIDERS`. Only AWS `ec2` has a real runtime (`AS/api/runtimes/ec2.py`: one instance per app,
  SSM Run Command, CloudWatch logs, public DNS over HTTP; its entry sets `needs_provider_opt_in = False`, so `VM_ENABLED`
  alone enables it and the native Terraform root `_generate_config_ec2` builds the shared network/profile/registry/builder,
  plus managed databases (RDS etc.) in the same VPC, mock-verified only: `docs/EC2_DATABASES.md`);
  `gce` and `azure_vm` still refuse deploys, and their modules are validate-only.
- `REAL_PROVISIONING_PROVIDERS` (comma list, the same value in infrastructure- and application-service, needs
  `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` outside dev) gates every non-AWS real path: availability in
  `/capabilities` (`adapter.available()` = GA, demo, or listed + `real_path_configured()`), `LayoutProvisioner`
  (GCP/Azure Terraform; runs get fresh OIDC tokens from a loopback endpoint, `api/services/oidc_token_server.py`,
  through the `terraform_session` port), the serverless and cluster-access brokers, and BYO. GCP/Azure mock-verified,
  never applied to a real account; BYO agent mode run on a real cluster.
- Statuses (`shared/cloud_catalog.py`, `STATUS_LABELS`): `ga` (AWS; BYO, whose adapter sets `requires_operator_opt_in`
  so real clusters still need `byo` in `REAL_PROVISIONING_PROVIDERS`); `beta` = live, real-capable, not yet verified on a real
  account (GCP, Azure); `preview` = no real runtime yet (the VM kinds, on every provider). Gating is by
  `REAL_PROVISIONING_PROVIDERS`, never by the label (`adapter.available()` treats everything but ungated `ga` alike).
- Never describe a Beta or Preview target as verified on a real cloud account.

## Source providers

Dark: `SOURCE_PROVIDERS_ENABLED` (off, same value in infrastructure- and application-service, reported in
`/capabilities` as `source_providers`). GitHub stays the default; GitLab (gitlab.com and self-managed) and
Bitbucket Cloud connect with a user-pasted access token, validated live and sealed under
`GITHUB_TOKEN_ENCRYPTION_KEYS` (`SourceCredential`, per user). One `SourceProvider` port and registry in
application-service `api/sources/`; `api/tests/test_source_provider_ports.py` fails on provider branches outside it.
Self-managed base URLs go through `api/sources/safe_http.py` (https, public addresses only, checked at connect time).
Mock-verified only, never run against real gitlab.com or bitbucket.org. `docs/SOURCE_PROVIDERS.md`.

## Fix pull requests

Dark: `FIX_PULL_REQUESTS_ENABLED` (off, same value in infrastructure- and application-service, reported in
`/capabilities` as `fix_pull_requests`). Failure cards and the new-application plan notice can raise a structured fix
(`api/fixes/registry.py`, one generator function each) as a pull (merge) request in the user's own repository through
the `SourceProvider` change methods (`api/sources/changes/`): new branch `launchpad/fix-<id>`, never a force or a write to the
target branch, one open request per repo and fix, committed as the connected account, preview dialog first, session JWT only
(API tokens, CLI and MCP list only), per-user hourly limit, `audit.fix_pull_requests` log. Never widens default scopes.
Verified only against fake provider servers. `docs/SOURCE_PROVIDERS.md`.

## Pull request previews

Dark: `PREVIEW_DEPLOYMENTS_ENABLED` (off, same value in infrastructure- and application-service, reported in
`/capabilities`) plus a per-application opt-in. A preview is a child `Application` row (`PullRequestPreview`)
in the parent's infrastructure, built and torn down through the normal deploy and cleanup paths; capped,
smallest size, TTL-reaped, no database by default, forks ignored. Never run on a real account.
`docs/PREVIEW_DEPLOYMENTS.md`.

## Workers and cron jobs

`Application.kind` is `web`, `worker` or `cron` (`docs/BACKGROUND_JOBS.md`), behind `BACKGROUND_JOBS_ENABLED` in
application- and infrastructure-service. `shared/cloud_catalog.py` `Compute.app_kinds` says which computes offer the
background kinds; `application-service/api/jobs/registry.py` maps each such compute to one `JobRunner`
(`api/jobs/runners/`: ECS = EventBridge Scheduler + RunTask, Kubernetes = Deployment/CronJob through
`api/k8s/background.py`, EC2 = SSM + systemd timer) and `test_background_jobs_api.py` keeps the two in step. Cron on
AWS needs IAM policy v18 (scheduler grants). Never describe workers or cron as verified on a real account.

## Auth model

- **User auth:** JWT issued by auth-service; Django services verify it in `shared/middleware/authentication.py`.
- **Service-to-service:** gateway injects `X-INTERNAL-TOKEN`; enforced by `shared/middleware/internal_auth.py` with per-service exempt paths/prefixes in each `core/settings.py`.
- **Keyless AWS trust:** infrastructure-service is an OIDC issuer (`api/services/oidc_issuer.py`;
  `/.well-known/{openid-configuration,jwks.json}` via Caddy → gateway `/api/oidc/*`; keys in
  `LAUNCHPAD_OIDC_SIGNING_KEYS`, sealed, first signs, all published; RUNBOOK §4g). Per-infra trust mode in
  `provider_identity.trust_mode` (`api/cloud_providers/aws/trust.py`): `web_identity` (unsigned
  AssumeRoleWithWebIdentity, 5-min token `sub=infra:<id>`, `aud=sts.amazonaws.com`; every session first checks
  the role's trust pins aud+sub with `StringEquals`) or `external_id` (absent = this; platform IAM user keys).
  New infras default to `web_identity` once the issuer is set (`AWS_DEFAULT_TRUST_MODE=external_id` rolls back);
  the Refresh callback migrates after proving the new trust. application-service gets keyless sessions from
  `internal/infrastructures/session-credentials/` (`X-INTERNAL-TOKEN` + `SESSION_BROKER_TOKEN`). Then production
  needs no `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN` or platform keys in infrastructure-service. `docs/KEYLESS_TRUST.md`.
- **API tokens** (`API_TOKENS_ENABLED`, default off; `docs/CLI.md`, `docs/MCP.md`): `lpt_` bearer tokens created in Settings, SHA-256 hashed in auth-service (`api_tokens`), scopes `read` and `deploy` only. `shared/middleware/authentication.py` sends them to auth-service `/api/v1/api-tokens/introspect` (internal token, never routed by the gateway) on every request (no cache, so revocation is immediate), after `shared/auth/api_token.py` `TOKEN_ROUTES` (default deny) names the scope the route needs. The role still comes from the Membership mirror, so a token never exceeds its user. Tokens cannot manage tokens (session JWT only) and are not an auth exemption.
- **Sign-in methods:** GitHub always; Google, GitLab, Bitbucket and email sign-up behind `GOOGLE_SIGNIN_ENABLED` / `GITLAB_SIGNIN_ENABLED` / `BITBUCKET_SIGNIN_ENABLED` / `EMAIL_SIGNUP_ENABLED` (auth-service, default off; `GET /api/auth/methods` lists them as `methods`). GitLab and Bitbucket go through the OAuth provider registry in auth-service (`src/service/oauth/`) and also create the source connection (sealed tokens on the registered event, refreshed on use; mock-verified only). One verified email is one account and one credential row; a new method attaches to it, never beside it. Unverified emails never link; the password of an email sign-up is set at code verification. Connecting a source is separate from signing in: any signed-in account connects GitHub from Settings > Connected sources (`POST /api/user/github/link`, signed state naming the row, same row for `users` and `invited_users`; `docs/SIGN_IN_METHODS.md`), GitLab and Bitbucket by pasted token. A legacy row with no `account_id` is linked on Google sign-in when no other row holds the account.
- **Onboarding token:** single-use, SHA-256-hashed token on `Infrastructure` (`issue_onboarding_token()`), burned by the onboarding callback.
- **Organizations (F9):** `ORGS_ENABLED` defaults on in auth-service, the three Django services and the frontend (`NEXT_PUBLIC_ORGS_ENABLED`, on unless `false`); roles come from org Membership, not `invited_users`. Rollout order and rollback caveats: `docs/ORGS_CUTOVER.md`.
- **Token lifetimes:** 15-minute access JWT, 30-day refresh token (`JWT_EXPIRES_IN` / `JWT_REFRESH_EXPIRES_IN`); refresh tokens rotate on use.
- **GitHub OAuth token:** sealed at rest with AES-256-GCM (`enc:v1:` prefix) under `GITHUB_TOKEN_ENCRYPTION_KEYS`, the same key list in auth-service and application-service; the only reader is `application-service/aws/github_source.py`. It lives in `metadata.github` of the row's `users` or `invited_users` record (the latter has a nullable `metadata` column) and reaches application-service in the `auth.user.registered` event. Rotation and backfill: `deploy/ec2/RUNBOOK.md` §7.
- **GitHub webhooks:** per-app secret, validated with `hmac.compare_digest` on `X-Hub-Signature-256`.

## Roadmap

The old `plan/` folder (per-feature design notes F0-F11, hardening, ROADMAP) was removed; it is in git
history before this change and its claims were stale by design. Verify against the code. The one
operational piece kept is `docs/ORGS_CUTOVER.md`.

## IAM policy source of truth

`LaunchpadDeploymentPolicy` is defined once, as data, in
`deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json`.
Every customer-facing copy — the heredocs in `create_aws_role.sh` and the four blocks in
`docs/IAM_POLICIES.md` — is a generated region between `BEGIN GENERATED` / `END GENERATED`
markers. **Never hand-edit those regions**; edit `policy.json` and run:

```bash
python deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/generate.py --write
```

CI runs the same script with `--check` (job `check-iam-policy`) and fails on any drift.

The public `/security` page renders a hand-written summary of the policy from
`launchpad-frontend/lib/iam-policy-summary.ts`, which records `policyVersion`.
`api/tests/test_landing_policy_summary.py` (infrastructure-service) fails when that number
differs from `policy.json`'s `version`: rewrite the summary's groups for the new policy, then
set `policyVersion` to match.

EKS-only grants live under `compute_type_statements` in the same file. The script selects a
policy by `LAUNCHPAD_COMPUTE_TYPE` and substitutes `__LAUNCHPAD_ACCOUNT_ID__` at run time —
the heredocs stay quoted, so the account id cannot be a shell variable, and it must not be
widened to `*` because the EKS `Deny` uses `NotResource`, where a wider account matches
fewer resources and weakens the backstop.

Changing the granted actions requires bumping `version` in `policy.json` — the generator
binds each version to a content hash of its statements and refuses to redefine a released
one. The script reports that version on both callbacks; it lands on
`Infrastructure.policy_version`, and the dashboard flags infrastructures whose applied
version is behind **for their compute type** so customers re-run the *Refresh policy*
snippet before a deploy hits `AccessDenied`. A version bump made for one compute type
(e.g. an EKS-only grant) does not flag infrastructures of another compute type whose
rendered document didn't change.

GCP, Azure and BYO grants live in `api/cloud_providers/{gcp,azure,byo}/policy.json` with the same
version-and-hash discipline; regenerate with
`python deployment-services/infrastructure-service/api/cloud_providers/cloud_policy_generate.py --write`
(regions in their scripts, docs and `launchpad-frontend/lib/cloud-policy-summary.ts`; CI runs `--check`).

**Bumping the policy version requires bumping `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` in the
same release.** The frontend pins `create_aws_role.sh` to a commit SHA; until that ref
moves, the refresh snippet fetches the old script, reinstalls the old policy, and reports
the old version — so the stale flag never clears and the customer never gets the grants.

## Onboarding flow

AWS below. GCP, Azure and BYO run their own script, which posts
`{infra_id, onboarding_token, provider, account_id, identity, policy_version, mock}` to the same
callback; `IdentityCallbackAdapter.complete_onboarding` validates the identity, seals any secret and
finishes onboarding (`docs/ONBOARDING_{GCP,AZURE,KUBERNETES}.md`).

1. Dashboard `POST /api/infrastructures/` → gateway → infrastructure-service creates infra + PENDING environment (with the chosen `compute_type`), mints onboarding token (returned once).
2. Frontend renders a `create_aws_role.sh` command with `LAUNCHPAD_INFRA_ID`, `LAUNCHPAD_ONBOARDING_TOKEN`, `LAUNCHPAD_EXTERNAL_ID`, `LAUNCHPAD_CALLBACK_URL`, `LAUNCHPAD_COMPUTE_TYPE`, `LAUNCHPAD_PLATFORM_ACCOUNT_ID`, `LAUNCHPAD_PLATFORM_USER` exported, or, when the infra's `provider_trust.default_mode` is `web_identity`, `LAUNCHPAD_TRUST_MODE=web_identity` + `LAUNCHPAD_OIDC_ISSUER` instead of the platform/ExternalId ones (the script then creates the IAM OIDC provider and a trust statement with `<issuer host>:aud`/`:sub` from `policy.json`'s `web_identity_trust`, and drops the infra's own ExternalId once the callback succeeds). `LAUNCHPAD_COMPUTE_TYPE` defaults to `ecs_fargate`; `eks` adds the scoped EKS statements to the IAM policy. `LAUNCHPAD_PLATFORM_ACCOUNT_ID`/`LAUNCHPAD_PLATFORM_USER` are parsed server-side from `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN` (infrastructure-service `core/settings.py`) and returned on the infra create/detail/list response as `platform_account_id`/`platform_user`. The script has no hardcoded default for either (outside `LAUNCHPAD_MOCK=1`), so a stale value here can no longer name the wrong AWS principal in the customer's trust policy.
3. Customer runs the script in their AWS account: creates role + policy, then POSTs `{infra_id, account_id, onboarding_token}` to `/api/infrastructures/onboarding/callback` (no JWT; token-authenticated).
4. Callback verifies `infra.code == account_id` and the token hash, runs `authenticate_infrastructure` in the reported `trust_mode` (AssumeRole with ExternalId, or AssumeRoleWithWebIdentity), burns the token, publishes `infra.created` to RabbitMQ, enqueues provisioning.
5. Re-running `create_aws_role.sh` with a script API key (the dashboard's *Refresh policy* snippet) refreshes the IAM policy + trust policy in place for already-onboarded accounts and posts the policy-refresh callback.

## Dev environment

```bash
cd infra/.docker && docker compose up -d   # DBs/MQs; env vars from .env
```
Each Python service has an `env.example`. Identity services: `pnpm install` at `identity-services/`. Frontend: `pnpm dev` at `launchpad-frontend/`.

## Production deploy (single EC2)

`deploy/ec2/` holds the compose stack, Caddyfile, per-service credential init scripts, deploy/backup/smoke
scripts and `RUNBOOK.md` (human steps, approval gates, known gaps). Only Caddy publishes ports (none in Cloudflare Tunnel mode, `EDGE_MODE=tunnel`); the dashboard
and API share one origin (`launchpad1.aklamaash.me`). Customer app hostnames live in customer accounts;
the old platform zone `launchpad.aklamaash.me` is legacy (RUNBOOK §4f). Releases are cut with `workflow_dispatch` (`services=all`) so every image shares
one SHA; the frontend bakes `NEXT_PUBLIC_*` in at build time, so the repo variable `PUBLIC_GATEWAY_URL` must
exist. Besides SSH, RUNBOOK §3b lists second doors (Tailscale SSH, Cloudflare tunnel SSH, a supervised sshd) and §6d an
opt-in, off-by-default pull updater (`pull-updater.sh` + `launchpad-updater.{service,timer}`): it promotes only a
release pointer signed with an offline SSH key pinned on the host (`sign-release.sh`), never anything CI can publish.
`deploy.sh` and `promote.sh` share `releases/deploy.lock` (exit 75 = busy).
Real env files live only on the host (`deploy/ec2/env/*.env` is git-ignored); `check-env.sh` validates them.
The prod compose sets `DEPLOY_ENV=production` in every process that reads `MODE`: `MODE=dev` and
`AWS_ENDPOINT_URL` are then startup errors, and mock script runs / demo (`is_mock`) infras are refused
(RUNBOOK §4c, `shared/mode.py`).
**A production host needs no platform AWS value.** That holds when trust is keyless
(`LAUNCHPAD_OIDC_*` plus `SESSION_BROKER_TOKEN`), the legacy builder is off and the legacy DNS zone is
off. The env templates leave the platform keys, the principal ARN, `PLATFORM_BUILDER_*` and
`PLATFORM_DNS_*` commented out, and `gen-env.py` writes no dns-writer.env without `--legacy-dns`.
Placeholder platform values are startup and `check-env.sh` errors only for a legacy path that is on:
external_id default trust, `LEGACY_PLATFORM_BUILDER_ENABLED`, or `LEGACY_PLATFORM_DNS_ENABLED`.
`ALLOW_NO_PLATFORM_AWS=1` exists only for that legacy case. `deploy/ec2/aws/PLATFORM-AWS-CHECKLIST.md`
is the optional legacy setup.
The demo profile (`DEPLOY_ENV=demo`, `MODE=dev`; `set-demo-mode.sh` / `set-real-mode.sh`, both need
`LAUNCHPAD_TEST_HOST=1`) simulates every provider and is seeded by `demo/seed-demo.sh` (RUNBOOK §4d,
`docs/DEMO.md`). Ops metrics: `GET /api/v1/metrics/` on application- and infrastructure-service,
off (404) until `METRICS_TOKEN` is set, bearer-authenticated, not routed by the gateway; optional
Prometheus overlay in `deploy/ec2/prometheus/`; `doctor.sh` reads it (RUNBOOK §8).
Quotas (application-service, per hour, `0` disables): `PLATFORM_BUILD_MAX_PER_USER_PER_HOUR=20`,
`PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR=40`, `DEPLOY_QUOTA_PER_USER_PER_HOUR=30`,
`DEPLOY_QUOTA_PER_ORG_PER_HOUR=60`; a hit is a 429 with `code: quota_exceeded` and `Retry-After`.

## CI (.github/workflows/ci.yml)

Target: a PR's wall-clock is its slowest job, kept under ~3 minutes by fanning work out, not by dropping checks.
- **Parallel jobs.** Test and check jobs are matrices (onboarding scripts per script family, terraform per tree,
  identity static/auth/other, deploy-config compose/guards/scripts); add a new script test to a matrix entry, not to a long serial job.
- **Sharded pytest.** `test-python` runs application-service in 4 shards and infrastructure-service in 2, each with
  `pytest -n auto --dist worksteal` (pytest-xdist; Django test DBs are in-memory SQLite, one per worker) and
  `-p pytest_shard --shard i/n` (`.github/ci/pytest_shard.py`: stable crc32 of the node id, no durations file).
  The job `Tests (all shards)` is the single check that goes green only when every shard did. Parametrize ids
  must be deterministic (no `uuid4()`/random keys in the id), or xdist aborts with "Different tests were collected".
  Locally: `PYTHONPATH=.github/ci pytest -n auto -p pytest_shard --shard 1/4` from the service directory.
- **Kind lanes are path-gated.** `test-k8s-kind` (direct and agent, ~10 min) always runs on pushes to main, nightly
  (03:17 UTC) and `workflow_dispatch`. On a PR the `changes` job runs them only when the diff touches `deploy/k8s-kind/`,
  `k8s-agent/`, application-service `api/k8s/` or `api/builds/`, infrastructure-service `api/cloud_providers/byo/`,
  `deployment-services/shared/k8s/`, `deployment-services/requirements.txt`, any `Dockerfile*`, `*kind*` tests,
  the k8s onboarding scripts, `.github/ci/` or `ci.yml` itself. A skipped lane counts as passing, so a PR that
  does not touch those paths is mergeable without them. Add a path to the `case` in the `changes` job when a lane starts depending on it.
- **Concurrency.** A new push cancels the older run of the same PR; main, nightly and manual runs are never cancelled.
- **Caches.** pip (setup-python), pnpm store (setup-node), Next `.next/cache`, terraform provider plugins.

- check-iam-policy: `iam_policy/generate.py --check` (AWS) and `cloud_policy_generate.py --check` (GCP/Azure/BYO): fail on drift from `policy.json`.
- test-onboarding-script: one parallel job per script family (AWS, GCP/Azure onboarding, GCP/Azure teardown, Kubernetes, cleanup verifier): the `app_scripts/tests/test_*.sh` files, each against a stubbed CLI, plus shellcheck.
- check-cfn-template: cfn-lint over the generated CloudFormation templates.
- check-python (gateway, payment, deployment-services, k8s-agent): `python -m compileall <dir> -q` and `ruff check <dir>` (config: root `ruff.toml`).
- test-python: `pytest` in application-service (4 shards), infrastructure-service (2 shards) and payment-service, then `Tests (all shards)`.
- test-fakecloud: `pytest -m fakecloud` in infrastructure-service: the real GCP and Azure adapters over HTTP against
  `deployment-services/fakecloud/` (fake STS/Entra verifying Launchpad's signed tokens, Cloud Run / Container Apps runtime
  operations, in-account builds, discovery, teardown, failure hints) plus `terraform validate` of the rendered roots;
  reached through `CLOUD_API_ENDPOINT_URL_<PROVIDER>` (`api/cloud_providers/endpoints.py`, forbidden in production).
  `docs/FAKE_CLOUDS.md`.
- test-k8s-kind (path-gated on PRs, see above): `deploy/k8s-kind/run-kind-lane.sh`, a matrix of two parallel jobs on separate real kind clusters (`Kubernetes lane (kind, direct)` and `Kubernetes lane (kind, agent)`, selected by `LANE=direct|agent|all`, default `all`). `direct`: deploy, rollout, rollback, logs, BYO onboarding through `create_k8s_service_account.sh` (incl. an authenticated registry), an in-cluster BuildKit build, the base-domain host route, teardown. `agent`: BYO agent mode (the agent image built and loaded, the Launchpad side forbidden to dial the API server, deploy/logs/sleep/wake/delete, discovery and teardown through the agent).
- test-k8s-agent: `pytest k8s-agent/tests` — the agent's own guarantees (signature, expiry, replay, allowlist, revocation).
- check-terraform: `terraform fmt -check -recursive` over `infra/{aws,gcp,azure}` in infrastructure-service and the three platform trees, then `init -backend=false && validate` per module and per golden example root (no plan/apply — CI has no cloud credentials).
- check-identity: `pnpm install --frozen-lockfile`, `pnpm --filter @launchpad/common build`, `pnpm format` (prettier --check), `pnpm lint`, `pnpm -r --workspace-root=false exec tsc --noEmit`, service tests.
- check-cli: in `cli/`, `pnpm install --frozen-lockfile`, `pnpm format`, `pnpm lint`, `pnpm typecheck`, `pnpm build`, `pnpm test` (fake API server), `pnpm smoke` (packs both packages, installs the tarballs, MCP stdio handshake).
- check-frontend: lint, typecheck, and a production build.
- check-e2e: Playwright suite typechecks and lists its specs (the suite itself needs a demo stack: manual/nightly, `e2e/README.md`).
- check-deploy-config: `deploy/ec2` compose renders with the example env files in direct and tunnel mode, only `caddy` publishes ports (nothing in tunnel mode), Caddyfile validates, production-guard and demo-mode tests, scripts are executable and shellcheck-clean.
- test-gateway: `pytest tests` in gateway-service.

`publish.yml` builds and pushes images (every push to main; releases via `workflow_dispatch`). Floci (local AWS emulator) is a manual lane on a test host, not CI: `docs/LOCAL_AWS_EMULATOR.md`.

Run the matching commands locally before pushing; prettier failures are the most common CI break in identity-services.

## Tests

- infrastructure-service: `pytest` from `deployment-services/infrastructure-service/` (uses `test_settings.py`, see `pytest.ini`).
- application-service: `pytest` from `deployment-services/application-service/`.
- gateway-service: `pytest tests` from `gateway-service/` (also a CI job; tests must not depend on a developer's local `.env`, e.g. `DEBUG`).
- Onboarding scripts: `bash app_scripts/tests/<test>.sh` (no cloud CLI needed).
- kind lane: `deploy/k8s-kind/run-kind-lane.sh` (needs Docker, kind, kubectl; `LANE=direct` or `LANE=agent` runs one half).
- Browser suite: `e2e/stack/run-remote.sh` (brings up a demo stack on a test host; `e2e/README.md`).

## Conventions

- Django routes are versioned `/api/v1/...`; the gateway exposes them unversioned as `/api/...`.
- Each Django service derives `ALLOWED_HOSTS` from `core/allowed_hosts_config.py` (env-driven).
- RabbitMQ events: producers/consumers under each service's `messaging/`; DLQ tooling in `inspect_dlq.py`.
- Auth-exempt endpoints (webhooks, onboarding callback) must be listed in BOTH the JWT middleware exemptions and `INTERNAL_AUTH_EXEMPT_*` settings.
- Never use a truncated UUIDv7 (or any UUIDv7 prefix) as a namespace/uniqueness key. Its leading 48 bits are a Unix-millisecond timestamp, so a short prefix only advances every ~65 seconds platform-wide and is forceable from any timestamp the row exposes (`created_at`, etc). This applies to DNS labels, cert SANs, resource-name prefixes, cluster names, and cache keys — see `Infrastructure.dns_label` (independent random token) and `Database.module_name()` (full-UUID hash, never a slice) for the two correct patterns.
