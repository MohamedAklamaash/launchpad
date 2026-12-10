# EKS deployment target — implementation status

Implementation notes for the EKS compute target: where each security control landed,
which decisions were taken deliberately, and what is knowingly still open. Kept after
merge as the record behind `docs/EKS_DEPLOYMENT_TARGET_PLAN.md`.

- **Plan**: `docs/EKS_DEPLOYMENT_TARGET_PLAN.md` (authoritative; includes the security
  review that returned BLOCK and the finding-by-finding resolution table)
- **Tests**: `deployment-services/venv/bin/python -m pytest`, run from each service
  directory (there is no `pytest` on PATH).

## Done — all 5 phases implemented

All five phases are implemented and merged into the branch; the State column records
which commit introduced each.

| Phase | Content | Landed in |
|---|---|---|
| 1 Plumbing | `ComputeType` enum, `Infrastructure.compute_type` both services (immutable, `EKS_ENABLED`-gated at create **and** at provision dispatch), producer/consumer payloads, gateway body, migrations infrastructure `0019`/`0020` and application `0024`–`0028` (renumbered behind #63 — see the re-merge note below) | committed `dd7d7cd` |
| 2 Onboarding + STS | scoped+gated EKS IAM in `create_aws_role.sh`, `DurationSeconds=7200` w/ 3600 fallback, **credential persistence removed at both writers**, purge migrations infrastructure `0020` and application `0025` | committed `dd7d7cd` |
| 3 Provision/destroy | `shared/k8s/{token,client}.py`, `modules/eks` (Auto Mode), vpc `enable_elb_subnet_tags`, per-orchestrator config builders, `eks_bootstrap.py`, `eks_teardown.py`, `kubernetes==31.0.0` | committed `dd7d7cd` |
| 5 Surface | frontend compute selector + EKS CPU/memory, notification buckets, `check-terraform` CI job, docs incl. stale-`infra/aws/` fix | committed `dd7d7cd` |
| 4 Deploy | `EKSDeployer`, `aws/eks.py`, `aws/container_config.py`, `api/common/naming.py`, `mock_k8s.py`, migrations application `0026`/`0027`, 6 new test files | committed `e07aaed` |

## Security must-fixes — where each landed

C1 scoped EKS IAM + Deny on access-entry APIs for non-`infra-*` → `app_scripts/create_aws_role.sh`
(verified: renders correctly, ECS document byte-identical to HEAD).
C2 restricted `public_access_cidrs` + audit logs → `modules/eks`, hard-refusal in Python.
C3 CNI network-policy controller + NodeClass → `eks_bootstrap.py`; per-namespace policies in `deployer.py`.
C4 namespace-per-app + slug uniqueness scoped to infrastructure → `deployer.py`, application migration `0027`.
H1 fail-safe ALB reap (positive signal only + VpcId predicate + batch bound) → `eks_teardown.py`.
H2 both credential writers dropped + purge migrations → `authenticate.py`, `aws/session.py`.
H3 select on model column only, `cluster_version` allowlist, subprocess `env=` allowlist → `terraform_worker.py`.
H4 the two teardown paths that can reach a live cluster → `terraform_worker.py` (dispatch +
inline rollback). `infrastructure.py::delete_infrastructure` does not reap and does not need to:
its `never_provisioned` gate routes ACTIVE, and any ERROR that was ever onboarded or activated,
to async destroy — so the immediate-delete path is reachable only for PENDING, DESTROYED, or an
ERROR that never authenticated and never activated. That gate is the control; a future change
there is what would reopen H4, not the caller count.
H5 `expires_in=60` + signed `x-k8s-aws-id` → `shared/k8s/token.py`, asserted in `test_k8s_token.py`.
M1 `EKS_ENABLED` at dispatch → `run_worker.py`. M2 split access entries → `modules/eks`.
M3 pod security → `deployer.py`. M4 no captured-group interpolation → `infra-email.template.ts`.

## Post-implementation audit — done

A second security audit ran against the *implementation* (not the design) and returned
BLOCK with 1 CRITICAL and 3 HIGH. All are now fixed:

| Finding | Fix |
|---|---|
| CRITICAL: uniqueness enforced on `name`, not the derived slug — `"MyApp"` vs `"myapp"` collapse onto one namespace and silently overwrite another user's workload | `ApplicationService._reserve_slug`, under `select_for_update` on the infra row; covers create **and** rename; 3 regression tests |
| HIGH-2: caller-controlled `metadata` interpolated unescaped into generated HCL = RCE on the provisioning worker | `validate_infra_metadata` allow-lists keys and validates region/CIDR/version at the create boundary; EKS builder interpolates via `json.dumps` |
| HIGH-3: NodeClass `spec.networkPolicy=DefaultAllow` patch was a no-op writing the default value | Removed. The `amazon-vpc-cni` ConfigMap **is** the documented Auto Mode enable step and stays |
| HIGH-4: all three teardown paths called the reap, but the reap never deletes the cluster | ERROR-state EKS now routes to a real `terraform destroy` and stays `DESTROYING`, instead of reap-and-drop |
| MEDIUM-1: `allow-alb-to-nginx` had no `from`, matching every source | Scoped to own namespace + VPC CIDR, renamed `allow-serving-port` |
| MEDIUM-2: quota/limits/policies only applied when the namespace was newly created | Applied unconditionally (all 409-tolerant), so a partial failure self-heals |
| MEDIUM-5: compute-type CPU/memory gating was dead code (serializer never runs) | `_validate_compute_shape` on the real create path |
| LOW-1: `Deny` wildcards missed the plural List APIs | `eks:*AccessEntr*` / `eks:*AccessPolic*` |
| LOW-2: `0.0.0.0/0` refusal was a literal match (`0.0.0.0/1`+`128.0.0.0/1` walked through) | `ipaddress` parse + `/16` minimum prefix, in Python and in the TF validation block |

**HIGH-1 not fixed, deliberately**: the same customer policy grants `iam:*` on `*`, so the
EKS scoping is defense-in-depth rather than a containment boundary. Pre-existing, not
introduced here. Do not describe the scoping as a boundary in customer-facing docs. Tracked
as a follow-up: scope `iam:*` to `role/launchpad-*` + `infra-*`, with `PassRole` limited to
those and a `Deny` against `LaunchpadDeploymentRole` itself.

**Audit finding that did not reproduce**: the refresh-policy snippet omitting
`LAUNCHPAD_COMPUTE_TYPE`. `resolveOnboardingScript`'s `refresh` variant exists in the
library but no UI renders it, so there is no live snippet to fix; the manual instruction in
`USER_ONBOARDING_GUIDE.md` is the correct coverage until that UI exists.

## Remaining work

1. **Runtime verification against real AWS.** Mock-mode E2E now exists
   (`test_eks_e2e_mock.py`: create → onboard → provision → ACTIVE → destroy), but nothing has
   run against a real account. Workers must be started via `app_scripts/start-workers.sh` —
   they die if backgrounded from a tool call.
2. **NetworkPolicy enforcement can only be proven on a live cluster.** A manifest-shape test
   passes against an unenforced policy. Make a real denied-connection check part of the
   sandbox smoke test before flipping `EKS_ENABLED`.
3. **Code review never completed** — the reviewer agent died to a rate limit before
   reporting. The security audit completed; a general correctness review did not.
4. **ruff**: 524 findings on this branch vs **497 on unmodified `main`** with the same ruff
   version (0.16.5). The +27 are all in rule classes the codebase already carries (RUF012 on
   migrations, I001, BLE001). CI does an unpinned `pip install ruff`, so CI is red on main
   independently of this work.
5. **`terraform validate`** was run by an agent using a terraform binary it downloaded;
   terraform is not installed on this machine. Re-verify if that matters.

## Decisions taken (do not re-litigate)

- **`EKS_ENABLED` stays `False` in code.** The plan gates the flip on a real-mode sandbox
  smoke test that cannot be run here. It is env-driven, so this is opt-in-by-operator.
- **ECR `imageTagMutability = IMMUTABLE` deliberately NOT implemented** (audit LOW). The
  buildspec re-pushes `$APP_NAME-latest` every build for ECS; an immutable repo rejects that
  and would break ECS deploys. The audit assumed unique tags *replaced* `-latest`; the plan
  has them coexist.
- **Destroy re-auth now raises** instead of proceeding with empty credentials. Phase 2 removed
  the stored-credential fallback the old code degraded to; continuing would skip the EKS
  orphan reap and fail inside terraform anyway. The outer handler only logs, so the env stays
  `DESTROYING` and the reaper retries — correct for a transient auth failure.
- **`AmazonEKSBlockStoragePolicyV2`** (not V1) on the cluster role — current AWS Auto Mode docs.

## Noticed, not addressed (out of plan scope)

- `enforce_rightsizing.py:36` is now a fail-safe no-op post credential-purge, but still burns
  one AssumeRole per infra per run.
- `application_deployment_service.py:170` `_refresh_credentials` pre-warm is now a redundant
  STS call (session build always assumes fresh).
- `notification.py:29-38` still resolves the recipient as the globally-first `super_admin`,
  so infra notifications can be delivered cross-tenant. Pre-existing; more sensitive now that
  EKS error strings can carry a live cluster endpoint. *Since resolved:* `notification.py`
  now resolves the recipient from the infrastructure owner's user id (`_resolve_recipient`).
- GitHub token plaintext fallback at `aws/codebuild.py:128` reaches CodeBuild logs. Pre-existing.
  *Since resolved:* F7 removed the CodeBuild build path (`codebuild.py` is gone) and #197
  encrypts the token at rest.

## Suggested Phase 4 commit message

```
feat(eks): deploy applications onto EKS via the Kubernetes API

Namespace-per-application (app-{slug}) with PodSecurity baseline, ResourceQuota,
LimitRange and default-deny NetworkPolicy; nginx sidecar retained since ALB Ingress
cannot rewrite paths. Deploys assume the namespace-scoped ${cluster}-deploy role,
not cluster-admin. Unique per-deploy image tags alongside -latest so ECS is unchanged.

App name uniqueness moves from (user, infrastructure, name) to (infrastructure, name):
the deploy-time slug is derived from name, so two users on a shared infra could
otherwise collide on k8s object names and silently overwrite each other. Migration
0026 scans for duplicates and fails loudly rather than crashing on the constraint.
```

## Re-merge with main after #63 (managed databases) landed

`#63` merged first, so this branch was re-merged against it. Resolution notes:

- **Migrations renumbered.** Both branches forked the chain at the same number
  (infrastructure-service `0018`, application-service `0023`). The EKS migrations were
  renumbered to follow #63's — infra `0019`/`0020`, app `0024`–`0027` — with dependencies
  and `test_slug_uniqueness_migration.py`'s import updated. Git shows no conflict for this;
  Django refuses to run it.
- **`_generate_config_ecs` now carries #63's database module blocks.** Verified
  byte-identical to main's `_generate_config` by importing main's module and comparing
  output; `GOLDEN_ECS` in `test_terraform_config_generation.py` is now generated from
  main's own function rather than hand-written, so it pins upstream behaviour.
- **Dropped main's `credentials = {...metadata.get(...)}` reassignment** in
  `provision_infrastructure`. This branch stopped persisting STS credentials to
  `Infrastructure.metadata` (H2) and purges them by migration, so re-reading them there
  would have overwritten the live credentials from `authenticate_infrastructure()` with
  empty strings. The fresh credentials are used instead.

### Databases are gated to ECS — product decision, needs confirming

`database_service.create_database` now rejects `compute_type != ecs_fargate` with a 400.
The merge, not either branch alone, created this gap:

- `_generate_config_eks` emits no database module, so an EKS infra's database row would
  never provision and would land in ERROR on the next apply.
- Credential injection is ECS-only (`secrets`/`valueFrom` on the task definition). The EKS
  deployer has no Kubernetes Secret path at all.

Wiring databases for EKS needs both: a database module in the EKS builder (whose security
group ingress must come from somewhere other than the Fargate app SG, since EKS has no app
SG) and a Secrets Manager → k8s Secret path in `k8s/deployer.py`. Until then the gate keeps
customers out of a state that cannot resolve. Covered by
`test_database_api.py::test_create_rejects_eks_infrastructure`.
