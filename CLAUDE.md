# Launchpad

PaaS that deploys customer applications into the customer's own AWS account via
cross-account IAM AssumeRole (`LaunchpadDeploymentRole`, ExternalId = infrastructure id).

## Services

| Path | Stack | Role |
|---|---|---|
| `gateway-service/` | FastAPI | Public API gateway. Proxies `/api/*` to backend services, injects `X-INTERNAL-TOKEN`, Redis-backed rate limiting. Does NOT verify JWTs — passes `Authorization` through. |
| `deployment-services/infrastructure-service/` | Django/DRF | Customer AWS account onboarding (`Infrastructure` model, onboarding tokens, STS AssumeRole in `api/cloud_providers/aws/authenticate.py`), environment provisioning queue. `Infrastructure.compute_type` picks the compute target: `ecs_fargate` (default) or `eks` — set at create, immutable after, `eks` gated by `EKS_ENABLED`. Customer-account Terraform lives in `infra/aws/` *inside this service* (modules: vpc, ecs, ecr, alb, iam, security, secrets, eks); GCP/Azure (Preview) have `infra/gcp/` and `infra/azure/`, one module vocabulary rendered from layout data, validate-only and never applied (off unless `REAL_PROVISIONING_PROVIDERS`; see their READMEs). |
| `deployment-services/application-service/` | Django/DRF | Application CRUD, GitHub webhooks (per-app HMAC secret), deployments build on Launchpad's own platform infrastructure (`aws/platform_builder.py`, `infra/platform-builder/`) and push/deploy via ECS/ECR (`aws/` clients); EKS infras deploy via the Kubernetes API instead of ECS. |
| `deployment-services/shared/` | Python | Cross-service middleware: `middleware/authentication.py` (JWT), `middleware/internal_auth.py` (`X-INTERNAL-TOKEN`), AMQP resilience helpers. |
| `identity-services/` | pnpm TS monorepo | `services/auth-service` (issues/verifies JWTs), `services/user-service`, `services/notification-service` (email over SMTP with nodemailer; `deploy/ec2` defaults to Resend), `packages/common`. |
| `payment-service/` | Django/DRF | Stripe billing, dormant: Launchpad is free for now and payments are deferred. |
| `launchpad-frontend/` | Next.js (app router) | Dashboard. Onboarding script snippets generated in `lib/onboarding-scripts.ts`. |
| `app_scripts/` | bash | Customer-run onboarding script (`create_aws_role.sh`) — one idempotent script for both first-time bootstrap and later policy refresh; picks the callback by which credential is injected (the dashboard adds `LAUNCHPAD_MOCK=1` for demo `is_mock` infras to skip AWS entirely; production refuses such runs). Its IAM policy heredoc is **generated** — see *IAM policy source of truth*. |
| `infra/.docker/` | docker compose | Local dev stack: Postgres, MySQL, Mongo, Redis, RabbitMQ, Prometheus/Grafana. Ports come from `.env`; `docker-compose.override.yml` is applied automatically. |

Customer-account Terraform lives at
`deployment-services/infrastructure-service/infra/aws/`. There is no repo-root `infra/aws/`.

Three trees are the exception — **platform-owned** infrastructure, deliberately outside the
customer tree and not reachable by the provisioning worker's credentials (see each README):
- `infra/platform-dns/` — the Route53 zone for app hostnames, applied to a dedicated DNS account.
- `infra/platform-builder/` — F7's image builder (Fargate cluster, Kaniko task, source bucket);
  see `plan/F7-platform-builder.md`.
- `infra/platform-templates/` — F8's hosted CloudFormation templates (public-read S3 bucket
  for the onboarding quick-create link); see `plan/F8-cloudformation-onboarding.md`.

## Auth model

- **User auth:** JWT issued by auth-service; Django services verify it in `shared/middleware/authentication.py`.
- **Service-to-service:** gateway injects `X-INTERNAL-TOKEN`; enforced by `shared/middleware/internal_auth.py` with per-service exempt paths/prefixes in each `core/settings.py`.
- **Onboarding token:** single-use, SHA-256-hashed token on `Infrastructure` (`issue_onboarding_token()`), burned by the onboarding callback.
- **Organizations (F9):** `ORGS_ENABLED` defaults on in auth-service, the three Django services and the frontend (`NEXT_PUBLIC_ORGS_ENABLED`, on unless `false`); roles come from org Membership, not `invited_users`. Rollout order and rollback caveats: `plan/F9-teams-and-orgs.md` *Cutover checklist*.
- **Token lifetimes:** 15-minute access JWT, 30-day refresh token (`JWT_EXPIRES_IN` / `JWT_REFRESH_EXPIRES_IN`); refresh tokens rotate on use.
- **GitHub OAuth token:** sealed at rest with AES-256-GCM (`enc:v1:` prefix) under `GITHUB_TOKEN_ENCRYPTION_KEYS`, the same key list in auth-service and application-service; the only reader is `application-service/aws/github_source.py`. Rotation and backfill: `deploy/ec2/RUNBOOK.md` §7.
- **GitHub webhooks:** per-app secret, validated with `hmac.compare_digest` on `X-Hub-Signature-256`.

## Roadmap

`plan/README.md` is the status index for platform work — what is done, what is blocked, and
on what. Per-feature files there carry claims re-verified against `main`; `plan/ROADMAP.md`
is the original planning document and its claims are stale by design (it was written
against a branch that had not merged). Verify against the code before acting on either.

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

**Bumping the policy version requires bumping `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` in the
same release.** The frontend pins `create_aws_role.sh` to a commit SHA; until that ref
moves, the refresh snippet fetches the old script, reinstalls the old policy, and reports
the old version — so the stale flag never clears and the customer never gets the grants.

## Onboarding flow

1. Dashboard `POST /api/infrastructures/` → gateway → infrastructure-service creates infra + PENDING environment (with the chosen `compute_type`), mints onboarding token (returned once).
2. Frontend renders a `create_aws_role.sh` command with `LAUNCHPAD_INFRA_ID`, `LAUNCHPAD_ONBOARDING_TOKEN`, `LAUNCHPAD_EXTERNAL_ID`, `LAUNCHPAD_CALLBACK_URL`, `LAUNCHPAD_COMPUTE_TYPE`, `LAUNCHPAD_PLATFORM_ACCOUNT_ID`, `LAUNCHPAD_PLATFORM_USER` exported. `LAUNCHPAD_COMPUTE_TYPE` defaults to `ecs_fargate`; `eks` adds the scoped EKS statements to the IAM policy. `LAUNCHPAD_PLATFORM_ACCOUNT_ID`/`LAUNCHPAD_PLATFORM_USER` are parsed server-side from `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN` (infrastructure-service `core/settings.py`) and returned on the infra create/detail/list response as `platform_account_id`/`platform_user`. The script has no hardcoded default for either (outside `LAUNCHPAD_MOCK=1`), so a stale value here can no longer name the wrong AWS principal in the customer's trust policy.
3. Customer runs the script in their AWS account: creates role + policy, then POSTs `{infra_id, account_id, onboarding_token}` to `/api/infrastructures/onboarding/callback` (no JWT; token-authenticated).
4. Callback verifies `infra.code == account_id` and the token hash, runs `authenticate_infrastructure` (AssumeRole with ExternalId), burns the token, publishes `infra.created` to RabbitMQ, enqueues provisioning.
5. Re-running `create_aws_role.sh` with a script API key (the dashboard's *Refresh policy* snippet) refreshes the IAM policy + trust policy in place for already-onboarded accounts and posts the policy-refresh callback.

## Dev environment

```bash
cd infra/.docker && docker compose up -d   # DBs/MQs; env vars from .env
```
Each Python service has an `env.example`. Identity services: `pnpm install` at `identity-services/`. Frontend: `pnpm dev` at `launchpad-frontend/`.

## Production deploy (single EC2)

`deploy/ec2/` holds the compose stack, Caddyfile, per-service credential init scripts, deploy/backup/smoke
scripts and `RUNBOOK.md` (human steps, approval gates, known gaps). Only Caddy publishes ports (none in Cloudflare Tunnel mode, `EDGE_MODE=tunnel`); the dashboard
and API share one origin (`launchpad1.aklamaash.me`) and the platform zone `launchpad.aklamaash.me` is only
for customer app hostnames. Releases are cut with `workflow_dispatch` (`services=all`) so every image shares
one SHA; the frontend bakes `NEXT_PUBLIC_*` in at build time, so the repo variable `PUBLIC_GATEWAY_URL` must
exist. Real env files live only on the host (`deploy/ec2/env/*.env` is git-ignored); `check-env.sh` validates them.
The prod compose sets `DEPLOY_ENV=production` in every process that reads `MODE`: `MODE=dev`, placeholder
platform AWS values (unless `ALLOW_NO_PLATFORM_AWS=1`) and `AWS_ENDPOINT_URL` are then startup errors,
and mock script runs / demo (`is_mock`) infras are refused (RUNBOOK §4c, `shared/mode.py`).

## CI (.github/workflows/ci.yml)

- iam-policy: `iam_policy/generate.py --check` — fails if a generated policy region drifted from `policy.json`.
- onboarding-script: `bash app_scripts/tests/test_multi_infra_trust_policy.sh` — create_aws_role.sh against a stubbed `aws` CLI.
- Python services (gateway, payment, deployment-services): `python -m compileall <dir> -q` and `ruff check <dir>` (config: root `ruff.toml`).
- terraform: `terraform fmt -check -recursive` over `deployment-services/infrastructure-service/infra/aws`, then `init -backend=false && validate` per module (no plan/apply — CI has no AWS credentials).
- identity-services: `pnpm install --frozen-lockfile`, `pnpm --filter @launchpad/common build`, `pnpm format` (prettier --check), `pnpm lint`, `pnpm -r --workspace-root=false exec tsc --noEmit`.
- frontend: lint + typecheck.
- deploy-config: `deploy/ec2` compose renders with the example env files in direct and tunnel mode, only `caddy` publishes ports (nothing in tunnel mode), Caddyfile validates, scripts are executable and shellcheck-clean.

Run the matching commands locally before pushing; prettier failures are the most common CI break in identity-services.

## Tests

- infrastructure-service: `pytest` from `deployment-services/infrastructure-service/` (uses `test_settings.py`, see `pytest.ini`).
- gateway-service: `pytest tests` from `gateway-service/` (also a CI job; tests must not depend on a developer's local `.env`, e.g. `DEBUG`).

## Conventions

- Django routes are versioned `/api/v1/...`; the gateway exposes them unversioned as `/api/...`.
- Each Django service derives `ALLOWED_HOSTS` from `core/allowed_hosts_config.py` (env-driven).
- RabbitMQ events: producers/consumers under each service's `messaging/`; DLQ tooling in `inspect_dlq.py`.
- Auth-exempt endpoints (webhooks, onboarding callback) must be listed in BOTH the JWT middleware exemptions and `INTERNAL_AUTH_EXEMPT_*` settings.
- Never use a truncated UUIDv7 (or any UUIDv7 prefix) as a namespace/uniqueness key. Its leading 48 bits are a Unix-millisecond timestamp, so a short prefix only advances every ~65 seconds platform-wide and is forceable from any timestamp the row exposes (`created_at`, etc). This applies to DNS labels, cert SANs, resource-name prefixes, cluster names, and cache keys — see `Infrastructure.dns_label` (independent random token) and `Database.module_name()` (full-UUID hash, never a slice) for the two correct patterns.
