# Plan

Status of the platform roadmap. Every per-feature file's factual claims were re-verified
against `main` at `9c8743d`, and the F10 row and *Shipped since multi-cloud* at `e925dbb`;
`ROADMAP.md` is the original document and its claims were not.

## Status

| | Feature | Status | Blocked by |
|---|---|---|---|
| — | Phase 0 prework | **done**; the rate-limit carve-out is replaced by F0 | — |
| [F0](F0-rate-budget.md) | Per-user budget for customer-account calls + two unowned bugs | **done** (mock-verified) | nothing |
| [F1](F1b-tls-activation.md) | TLS, custom domains | **done** (mock-verified): Phase 1 (#68); decisions + zone terraform (#75); parts 1–2 (DNS writer; cert bootstrap, ACM policy v4, 443 listener, EKS group-name fix); part 3a (host URLs end-to-end: readiness contract, ECS/EKS deploy wiring, DNS `synced_at`, publish gating, backfill); part 3b (customer custom domains: claim/verify/list/delete API + dashboard UI, authoritative-TXT ownership, per-domain ACM, ALB SNI cap, teardown at every entry point, periodic re-validation) | zone not yet applied (real AWS) — see REAL-AWS-VALIDATION |
| [App URLs](../docs/APP_URLS_AND_DOMAINS.md) | App URLs, DNS and TLS in the customer's account (supersedes F1's platform zone) | **done** (mock- and Floci-verified): platform zone legacy and off by default (#340); CloudFront default URL, policy v12 (#344); custom domains via customer Route53/ACM and per-domain CloudFront (#347) | real AWS not run; EKS has no CDN URL yet |
| [No platform AWS](../deploy/ec2/RUNBOOK.md) | A production host needs no platform AWS value (keyless trust + in-account builds + customer-account URLs) | **done** (check-env/set-real-mode/guard tests): templates comment out every platform value; `ALLOW_NO_PLATFORM_AWS` only for a legacy path; dns-writer.env only with `gen-env.py --legacy-dns`; platform AWS checklist optional | real AWS not run |
| [F2](F2-runtime-logs.md) | Logs | **done** (mock-verified; see REAL-AWS-VALIDATION) | nothing technical |
| [F3](F3-rollback.md) | Rollback | **done** (mock-verified; see REAL-AWS-VALIDATION) | nothing |
| [F4](F4-cost-tagging.md) | Cost attribution | **done** (mock-verified; see REAL-AWS-VALIDATION) | nothing |
| [F5](F5-evidence-pack.md) | Compliance pack | **done** (mock-verified; see REAL-AWS-VALIDATION) | nothing |
| [F6](F6-exit-export.md) | Exit export | **done** (mock-verified; see REAL-AWS-VALIDATION) | nothing |
| [H](H-hardening.md) | Hardening follow-ups (H1–H7) | **done** — H1–H7 (mock-verified) | nothing |
| [F7](F7-platform-builder.md) | Platform-side image builds (fixes customer accounts with CodeBuild quota 0) | **done, real-AWS verified** (tickets 2–9, #129–#136); ticket 10 + retirement shipped together — `PLATFORM_BUILD_ENABLED` removed, it is the only build path, legacy CodeBuild cleanup (Nuke/exit-export) kept, `policy.json` v8 narrows `codebuild:*`. **Superseded 2026-12-11 by in-account builds** (owner: Launchpad holds no AWS account): a CodeBuild project per infrastructure (`infra/aws/modules/build`, policy v11, #342/#345), the `api/builds` port; the platform builder is now `LEGACY_PLATFORM_BUILDER_ENABLED` (off) | in-account builds not yet run on a real AWS account |
| [F8](F8-cloudformation-onboarding.md) | One-click CloudFormation onboarding, offered alongside `create_aws_role.sh` | **in progress** — tickets 1–7 merged (#147, #148, #152, #153, #155–#159). Remaining: ticket 8, real-AWS validation, then ticket 9 (flip on) | ticket 8 needs a clean AWS account with no existing `LaunchpadDeploymentRole`; ticket 9 follows ticket 8 |
| [F9](F9-teams-and-orgs.md) | Organizations with members and roles (owner/admin/developer/viewer, replacing single-owner-plus-flat-invite) | **in progress** — tickets 1–5 merged (#146, #149, #151, #154, #160), ticket 6 (invitations), 7 (permission-matrix enforcement) and personal-org creation merged, ticket 8 (ownership transfer, last-owner rules, policy-refresh owner check) merged, ticket 13 (org and member management HTTP surface) and ticket 10 (frontend) merged, ticket 11 (audit log HTTP surface, observability, create-then-switch retry) merged, ticket 12 (cutover: `ORGS_ENABLED` on by default, rollout in the plan's *Cutover checklist*) merged (#174), plus the auth-service security-review hardening PR (recycled-email GitHub binding, per-email invite rate limit, account-link advisory lock; see the plan's *Rollout notes*). `ORGS_ENABLED=false` remains the rollback. Ticket 9 is partly done: `organization_id` is `NOT NULL` on infrastructure, database and application rows (#178); `Billing` and the org-aware budget wait on payments. Owner decisions: Stripe/payments consolidation is deferred, and there is one global limit with no per-org tiers | nothing |
| [F10](F10-multicloud-and-compute-targets.md) | Multi-cloud: provider ports, GCP and Azure, BYO k8s, VM (Docker host), Cloud Run, Container Apps | **shipped; labelled Beta (live, real-capable, not yet verified on a real account; VM targets stay Preview), mock-verified; nothing applied to a real GCP/Azure account.** Provider registry and adapters (#238, #241); GCP/Azure onboarding scripts, generic callback, policy data (#232-#236); demo simulation for every provider and compute (#243, #244); GCP/Azure customer Terraform from one renderer, **validate-only, flag-gated (`REAL_PROVISIONING_PROVIDERS`), never applied** (#253, #259, #262); GKE/AKS cluster-access broker (#266, #276) and Cloud Run/Container Apps runtime broker (#301, #315), mock-verified; VM compute kind `ec2`/`gce`/`azure_vm` (#282, #286, #289, #316), demo-only: no real VM runtime; **BYO k8s** (#327-#329; owner decision 3: store it, sealed): a namespace-scoped ServiceAccount token sealed with AES-256-GCM, real clusters opt-in via `byo` in `REAL_PROVISIONING_PROVIDERS`, proven on kind in CI (`deploy/k8s-kind/run-kind-lane.sh`); no app TLS (needs 1b), no token rotation, kind only. **Azure trust** (owner decision 1: option 2, #335, #336): Launchpad's multi-tenant app + admin consent + a customer role and tag on one resource group, platform certificate, no per-customer secret; client-secret infrastructures keep working and migrate through the Refresh command; mock-verified, operator setup in `deploy/ec2/RUNBOOK.md` §4e. **Real-capable in production (lp-multicloud-real, 2026-12-16), still Preview and mock-verified:** keyless trust through Launchpad's OIDC issuer for Azure (federated credential, `web_identity`, default; #384) and GCP (Workload Identity Federation, one provider per infra pinned to `assertion.sub`, policy v4, security-reviewed; #388); production gate `REAL_PROVISIONING_PROVIDERS` + `real_path_configured()`, real GKE/AKS runtimes, `check-env.sh` rules (#395); in-account builds (Cloud Build / ACR Tasks through the broker, GCP policy v5; #397 and its follow-up). **Teardown (lp-td-gcp-azure, 2026-12-17), mock-verified:** destroy safety (Cloud SQL unprotected before destroy, peering abandoned, workspace hard-deleted, runtime services labelled; #406), customer-run `delete_{gcp,azure}_launchpad.sh` with read-only `--verify [--json]` and cost estimates (#416), GCP and Azure `TeardownPort`s (#423); guide and supervised rehearsals in [`docs/TEARDOWN_GCP_AZURE.md`](../docs/TEARDOWN_GCP_AZURE.md). Operator switch and first-real-run checklist: [`docs/MULTICLOUD_REAL.md`](../docs/MULTICLOUD_REAL.md). Recipe: [`docs/ADDING_A_PROVIDER.md`](../docs/ADDING_A_PROVIDER.md) | a first real GCP project / Azure tenant run (owner decision 2), then mark verified; the teardown rehearsals G and Z in `docs/TEARDOWN_GCP_AZURE.md` (owner approval, cost first); Azure grants for Key Vault, state backend and AKS RBAC (`infra/{gcp,azure}/README.md`); no real VM runtime; BYO builds need the legacy builder |
| [F11](F11-byo-onprem-kubernetes.md) | Your own (on-prem) Kubernetes cluster end to end: direct and outbound-agent reachability, in-cluster builds, exposure options, dashboard picker | **done on kind** (#418, #427, #432, #436, #439; lane fix #447): both connect modes, probe, deploy/rollback/logs/sleep/wake/delete, in-cluster BuildKit builds (BYO policy v4), base-domain host route, discovery and teardown over both transports, all proven by the CI kind lane; agent token rotation via Refresh. **GA since 2026-12-29**: agent mode ran end to end on a real cluster on 2026-12-28 (connect, in-cluster build, deploy, URL, logs, redeploy, rollback, delete, Delete everything, verifier certificate); direct mode remains kind-only; real clusters stay operator opt-in | a real on-prem cluster run (owner kubeconfig); databases on BYO and env-as-Secrets wait on the "no Secrets API" decision; release: script-ref bump for policy v4, `byo` in `REAL_PROVISIONING_PROVIDERS`, the `launchpad-k8s-agent` image |

## Shipped since multi-cloud (no feature file)

- **Quotas** (#322): builds and deploys per user and per org per hour at queue time, 429 naming the quota (`application-service/api/services/deploy_quota.py`).
- **Ops metrics** (#323): `GET /api/v1/metrics/` on application- and infrastructure-service behind `METRICS_TOKEN`, optional Prometheus overlay, `doctor.sh` check (RUNBOOK §8).
- **Log streams** (#320): access re-check, end at token expiry, platform-wide cap.
- **Org events** (#314, #317): dead-letter queue instead of silent drops; periodic membership reconcile.
- **UI redesign** (#272 onwards): [`docs/UI_DESIGN.md`](../docs/UI_DESIGN.md).
- **Browser regression suite** (#312, #325, #330): Playwright over the DEMO.md path on a demo stack ([`e2e/README.md`](../e2e/README.md)); CI typechecks it only.
- **Exit export and evidence pack per provider** (#290, #296, #302).

## Recommended order

0. **[F0 per-user budget](F0-rate-budget.md)** — F2, F4, F5 and F6 all add endpoints that
   call into the customer's account; each depends on a limit keyed on identity existing.
1. **[F4 cost tagging](F4-cost-tagging.md)** — the only item that gets *worse* by waiting.
   Tags are not retroactive, so every deploy before this ships is permanently unattributable.
2. **[F3 rollback](F3-rollback.md)** — prerequisites in, pure software, no external dependency.
3. **[F5 evidence pack](F5-evidence-pack.md)** — the hard half is built; the drift diff is small.
4. **[F1b TLS activation](F1b-tls-activation.md)** — start the NS delegation now regardless;
   that part is wall-clock, not work.
5. **[F2 runtime logs](F2-runtime-logs.md)** — highest remaining risk, lowest urgency.
6. **[F6 exit export](F6-exit-export.md)** — done; depended on F3, F5, and F1b part 1's
   teardown, all now shipped.

## Mock first, real AWS later

Real AWS has been exercised in recorded runs (Run 1 in
[`REAL-AWS-VALIDATION.md`](REAL-AWS-VALIDATION.md), and F7's builder verification), not
continuously. Every feature is built against the existing mock
seams (`is_mock` infrastructures, `LAUNCHPAD_MOCK`, botocore `Stubber`) and appends the
claims only real AWS can settle to [`REAL-AWS-VALIDATION.md`](REAL-AWS-VALIDATION.md).
"Done" in the status table means done against mocks until that checklist is ticked.

## Decisions made without the owner

Open questions in the feature files were resolved autonomously so work could proceed.
Each file records its choices under **Decisions** with the reasoning — all reversible.

## Two rules, both learned the hard way

**Re-verify every factual claim against `main` before starting a phase.** `ROADMAP.md` was
written against the unmerged EKS branch and described a codebase that did not exist for the
entire implementation run. Every line number in it is wrong; the truncation gap was four
sites not three; the immutable image tag was never built rather than built-and-ignored;
`container_config.py` did not exist; reconcile-apply had already been built by the
managed-database work; the `policy_version` delivery mechanism already existed.

**Run a security pre-review on each slice before implementing it.** It returned BLOCK twice
on F2 alone, and the second one was a live credential leak — a wrapped ElastiCache token
that survived into Postgres, Redis and an HTTP-served field because a whitespace-collapse
defeated the boundary assertions meant to catch it. No denylist would have caught it. Each
feature file states whether a pre-review is required and why.

## What the roadmap missed entirely

Three live leaks it never mentions, all found by *executing* the plan rather than reading
it, all now fixed:

- `Database.error_message` — raw terraform stderr served over HTTP (#70).
- `Application.error_message` — raw exception rendered in the dashboard (#73).
- `logger.error` / `logger.exception` — raw stderr and the platform IAM ARN into the
  platform log stream (#70).

That is the argument for continuing with this plan: it is a good map for a security review
to walk, not a specification to type in.

## Standing release actions

- [ ] **Bump `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF`.** It lives in the frontend's deploy
      environment, not the repo. Since #76, staleness is per compute type, so an ECS
      customer on v1 is no longer flagged by the EKS-only v2. The bump still matters: if the
      pinned ref predates #72 the script has no `LAUNCHPAD_COMPUTE_TYPE` handling, so **EKS
      onboarding installs the v1 policy without the EKS grants** and the stale flag can never
      clear. F4 bumped the policy to v3 (a base-statement change — the `ce:*` grant — so
      `required_version_for` is now 3 for **both** compute types) and requires the bump
      again in the same release this ships. F1b part 2 bumped it again to v4 (the `acm:*`
      grants — another base-statement change, so `required_version_for` is now 4 for both
      compute types) and requires the same bump in the release that ships it: until the
      pinned ref moves, cert bootstrap's `policy_version >= 4` gate skips TLS
      (`tls_status=POLICY_STALE`) for every customer who re-runs the onboarding/refresh
      script against the old ref. Per-app metrics bumped the policy to v5 (a base-statement
      change — `cloudwatch:GetMetricData` — so `required_version_for` is now 5 for both
      compute types) and requires the same bump in the release that ships it: until the
      pinned ref moves, the refresh-policy snippet reinstalls the old v4 policy and the
      metrics endpoint's `policy_refresh_required` (422) never clears for a customer who
      re-runs it.
- [ ] **Run `manage.py redact_stored_provisioning_text --dry-run`, then for real, before
      enabling the provisioning-logs endpoint.** Lossy by design, no reverse.
- [ ] Dismiss the GitGuardian incidents on #65 and #73 — both flagged AWS's published
      documentation credentials in test fixtures, since removed.

## Known issues on `main`

The per-user budget, the `databases` exemptions and the malformed-UUID 500 were owned by
[F0](F0-rate-budget.md), now done: a per-user Redis budget on the databases endpoints, the
gateway exemptions removed, and the malformed-UUID path returns 404. Phase 0's rate-limit
carve-out could not be built as specified — the gateway does not verify JWTs, `EXEMPT_PATHS`
is exact-match, and exempt meant *zero* limit on endpoints that AssumeRole into a customer
account — so F0 replaced it instead.

None open here (host-level gaps are in `deploy/ec2/RUNBOOK.md` §8). `Application.envs`, once listed here as plaintext, is encrypted at rest since
H1 (#94, Fernet under `APP_ENVS_ENCRYPTION_KEYS`), and the GitHub OAuth token since #197.
