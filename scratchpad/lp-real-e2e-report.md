# lp-real-e2e: real end-to-end run across AWS, GCP, Azure and on-prem Kubernetes

Run started 2026-12-28 (IST evening), owner AFK, real infrastructure authorised within the limits in the brief
(total spend under $10, AWS us-east-2 only, GCP gkm-solutions only, no billing enabled, every stage time-boxed,
cleanup has priority over testing).

Stack: separate production-mode Launchpad on test@100.125.20.116, compose project `lp-rege`, images at main
`2718730` (commit 27187300), frontend built from this checkout, public through a Cloudflare quick tunnel.

## Status board

| Target | Result | Notes |
|---|---|---|
| Stack (production mode, public URL, seeded user) | **PASS** | `MODE=prod`, `DEPLOY_ENV=production`, keyless issuer, real-capable providers on; public URL via an EC2+sslip.io relay after five Cloudflare quick tunnels failed to get DNS |
| A. AWS 797781631637 us-east-2 ECS Fargate keyless | **PASS** (Nuke: FAIL at `sweep`, finished customer-side) | keyless onboarding, provisioning 6 min, CodeBuild, CloudFront URL, logs, redeploy, signed webhook, rollback, RDS create/delete all PASS; 6 product bugs fixed in PRs, 1 severe |
| B. GCP gkm-solutions (billing off) | **PASS (expected failure surfaced)** | preflight FAIL on billing with the exact next step, API-enable failure translated; nothing created; `delete_gcp_launchpad.sh --verify` exit 0 |
| C. Azure | **BLOCKED** | the only subscription (`271e4904-2c4f-4beb-9b33-b94b4ab9581c`) is `Disabled` (`az account list --all`); nothing can be created, skipped per the brief |
| D. On-prem kind (agent mode, in-cluster build) | **PASS** | direct mode correctly refused (private API server); agent mode connect, 27 s BuildKit build, deploy, URL, logs, redeploy, rollback, delete, Delete everything + customer verifier certificate; 1 bug fixed (#466), 1 ops blocker (private agent image) |
| Cleanup proof | **PASS** | `verify_cleanup.sh`: nothing billable left in us-east-2/us-east-1; role, policy and the run's OIDC provider deleted; relay instance/SG/key pair/budget deleted; kind cluster, registry, stack, volumes, images and dirs gone on the test host; GCP verifier exit 0 |

## Baseline inventory (read-only, before anything was created)

- AWS 797781631637 (profile aklamaash-gkm, us-east-2 + us-east-1): 0 `launchpad:managed` tagged resources, no
  `LaunchpadDeploymentRole`, no Launchpad policies, one free IAM OIDC provider `launchpad1.aklamaash.me` (the live
  host's, not ours: left alone). Unrelated owner resources exist (finexcel/fs-review/kanban buckets, budgets): never
  touched.
- GCP gkm-solutions: billing disabled, no WIF pools, no service accounts, no buckets; I am roles/owner.
- Azure: the only subscription `271e4904-…` is **Disabled**.
- Test host: no kind clusters, no `lp-rege` containers/volumes; `lp-final` stack (another worker) runs on
  172.31.93.0/24, so this run uses 172.31.94.0/24.

## Log

### 23:00–23:40 IST: stack bring-up

- PASS: `gen-env.py` (laptop, sealed RSA-3072 OIDC key), production env patched for the run (`MODE=prod`,
  `DEPLOY_ENV=production`, `REAL_PROVISIONING_PROVIDERS=gcp,azure,byo`, `AZURE_DEFAULT_TRUST_MODE=web_identity`,
  quotas raised, dummy GitHub OAuth/SMTP values: GitHub sign-in is not used, the test user is minted through
  `UserFacadeService.upsertUser` inside auth-service like the e2e harness). `check-env.sh`: `env OK (direct mode,
  DEPLOY_ENV=production)`.
- PASS: compose project `lp-rege` on test@100.125.20.116 at images `2718730`, frontend built from this checkout,
  edge 172.31.94.0/24; all 16 services healthy; infrastructure-service logs `booting in MODE=prod — real AWS path
  active`. Seeded user `lp-rege-tester` (github_id 97000000042), tokens captured (never written to the repo).
- BUG (product, fixed): `ttl_hours` on infrastructure create was dropped by the `ALLOWED_CREATE_FIELDS` filter
  before it was read, so the wizard's trial TTL never applied. PR #454 (`lp-real-e2e-ttl-create`), three
  service-level regression tests, the first fails on main. Workaround on this stack: `POST .../ttl {"hours": 2}`.
- FAIL → workaround: Cloudflare quick tunnel **from the test host** cannot connect: outbound TCP 7844 to every
  Cloudflare edge IP is refused on that network (QUIC blocked too); `cloudflared` logs `connection refused`
  for 198.41.192.x/198.41.200.x. The laptop can reach 7844, so `cloudflare/cloudflared:2026.12.0` runs on the
  laptop with `--url http://100.125.20.116:28480` (Caddy's :80 published on the host's Tailscale address only;
  compose overlay uses `!override`, not `!reset`, which silently removes the port) and `systemd-inhibit` keeps the
  laptop awake. `CLOUDFLARED_IP` is the edge gateway, so Caddy trusts the forwarded client IP on that path.
- BLOCKED (external, in progress): the quick tunnel registers (`Registered tunnel connection … location=bom10
  protocol=quic`) and prints `https://magazine-distribute-champion-subscribe.trycloudflare.com`, but Cloudflare's own
  authoritative DNS returns NXDOMAIN for the name (DoH `Status: 3`, also from dns.google) after 10+ minutes; two
  earlier quick tunnels behaved the same. Without a resolvable public issuer, AWS and GCP cannot fetch
  `/.well-known/*`, so no keyless onboarding can start yet. A localhost.run fallback was refused by the
  tool-permission classifier and is not pursued.

### 23:45–00:10 IST: public URL via an EC2 relay; AWS connected keylessly

- DEVIATION (documented): five Cloudflare quick tunnels were tried; attempts 1–4 never got a DNS record (authoritative
  NXDOMAIN for 8+ min each; a known quick-tunnel failure mode), attempt 5 resolved only after 5.5 min and after the
  stack had already been rebuilt for the fallback. Fallback inside the named AWS account: one tagged
  (`lp-real-e2e=relay`) `t4g.nano` in us-east-2 (`i-0e70aa180a320b596`, `sg-0e91dc15b7733933f`, key pair
  `lp-rege-relay`, ~$0.01/h) running Caddy with a Let's Encrypt certificate for `18-218-113-216.sslip.io`, proxying to
  a reverse SSH tunnel from the laptop to the test host's Caddy. Public checks: `/api/health` 200,
  `/.well-known/openid-configuration` issuer `https://18-218-113-216.sslip.io`, JWKS one RS256 key with only
  `alg e kid kty n use`, dashboard 200 with that API origin baked in. The relay is **mine to delete** at the end
  (instance, volume, SG, key pair, plus the IAM OIDC provider named after it).
- PASS (UI): wizard AWS → account `797781631637`, region US East (Ohio), ECS Fargate, "Delete automatically after:
  1 day" → infrastructure `rege-aws` `01a2bded-0091-705e-b06f-4b98aa441baa`; the connect page showed the keyless
  command (`LAUNCHPAD_TRUST_MODE=web_identity`, `LAUNCHPAD_OIDC_ISSUER=https://18-218-113-216.sslip.io`,
  script pinned to `27187300`). Screenshots `shots/01-02` (the connect-page shot was kept out of the repo: it showed the single-use token).
- BUG confirmed live: `expires_at` was `null` after the wizard's "1 day" (PR #454). Safety net set by API:
  `POST /infrastructures/{id}/ttl {"hours": 2}` → `expires_at 2026-12-28T20:35:30Z`.
- PASS (real cloud shell = laptop, profile aklamaash-gkm): `create_aws_role.sh` preflight v2 all PASS (region, 11
  services, quotas, no leftovers; CloudFront quota SKIP), cost line `about $2.50/day`; created
  `LaunchpadDeploymentRole`, `LaunchpadDeploymentPolicy` (v14) and the IAM OIDC provider
  `18-218-113-216.sslip.io`; trust policy pins `:aud=sts.amazonaws.com` and `:sub=infra:<id>` with StringEquals.
- PASS (keyless for real): infrastructure-service logs show AWS fetching `/oidc/openid-configuration` and `/oidc/jwks`
  three times (18:34:38, 18:34:55, 18:35:01 UTC) and the callback finishing 202 in 10.3 s; the infrastructure is
  `is_cloud_authenticated=true`, `provider_trust.mode=web_identity`, `policy_version=14`, status PROVISIONING.
- BUG (product, to fix): the first AssumeRoleWithWebIdentity session hit `AccessDenied` on `iam:GetRole` (IAM
  eventual consistency seconds after the policy attach), the callback retried (attempt 1/3) and took 10.3 s, but the
  gateway's upstream timeout is 10 s: the script received **HTTP 504** and told the customer "re-run the same
  command", although onboarding had succeeded and the single-use token was already burned. Re-running would fail on
  the used token.
- NOTE: at callback time infrastructure-service logged `AMQP Producer not connected — buffering message` for
  `infrastructure.created`; watching whether the mirror catches up.

### 00:05–00:20 IST: AWS provisioned; BYO connected in agent mode; GCP wizard

- PASS: AWS provisioning `rege-aws` went PROVISIONING → **ACTIVE in about 6 minutes** (terraform apply 18:35:04 UTC,
  ACTIVE by 18:41 UTC; 9,773 log lines, 1,190 withheld). Tagged in us-east-2 (`launchpad:managed`): VPC, 5 subnets,
  2 route tables, IGW, NAT gateway + EIP, security group, ALB + listener + target group, ECS cluster, ECR repository,
  CodeBuild project, CloudWatch log group, state bucket `launchpad-tf-state-797781631637-us-east-2`, source bucket,
  DynamoDB lock table. Nothing in us-east-1 (the SCP-denied region) besides whatever CloudFront/ACM reports below.
- PASS (BYO, by design): the connect command in **direct** mode created the namespace, ServiceAccount, Role,
  RoleBinding, token and registry pull secret, and Launchpad refused the callback with HTTP 400
  `identity.server: server resolves to a private or loopback address Launchpad cannot reach` (kind's API server is
  `https://127.0.0.1:35657`). The script said the cluster objects were in place and only the report failed; the
  token was not burned. Direct mode is BLOCKED on this host (no public API server, Tailscale is CGNAT = private by
  the product's rule), as expected for an on-prem cluster.
- PASS (BYO, agent): clicking "No, it is private or on-prem" switched the command to `LAUNCHPAD_CONNECT_MODE=agent`;
  the rerun was idempotent (`unchanged` for every object), callback **202**, infrastructure
  `rege-kind` `01a2bdf1-894d-78d1-8026-d347d461851d` `is_cloud_authenticated=true`, `connect_mode=agent`,
  registry `lp-rege-registry:5000/launchpad/hello` (plain HTTP, auth), exposure ingress.
- BUG (release/ops, blocker for real BYO agent customers): the default agent image
  `mohamedaklamaash/launchpad-k8s-agent:latest` is a **private Docker Hub repository** (Hub API: object not found;
  the kind node: `pull access denied … insufficient_scope`), unlike the service images, which are public. A
  customer's cluster cannot pull it. Owner action: make the Hub repo public (or publish under a public name and
  change `BYO_AGENT_IMAGE`). Workaround here: the documented `LAUNCHPAD_AGENT_IMAGE` mirror path (image loaded
  into the kind node, `imagePullPolicy: IfNotPresent`).
- PR #460 (`lp-real-e2e-gateway-callback-timeout`): 90 s gateway timeout for the two callbacks + 4 tests.

### 00:15–00:20 IST: GCP (gkm-solutions, billing off)

- PASS (UI): wizard Google Cloud → `rege-gcp`, project `gkm-solutions`, Iowa (us-central1), Cloud Run →
  infrastructure `01a2bdf7-cef0-7bfe-807c-9641fe70c135`; the command carried `LAUNCHPAD_OIDC_ISSUER` (keyless only)
  and the pinned script.
- PASS (failure surfaced, by design): `create_gcp_service_account.sh` printed the plan (pool `launchpad`, provider
  `lp-263a98c743c0ea8503c0e486` trusting our issuer for this infra only, state bucket
  `gs://lp-tfstate-0f7509c90487626ba526`) and then **stopped at the read-only preflight**:
  `[FAIL] Billing is not enabled on gkm-solutions — Link a billing account: <console link>`, org-policy checks PASS,
  `Nothing was changed in your project. Fix them and re-run the same command.` Exit 1, token not burned.
- PASS (second surface): with the documented `LAUNCHPAD_SKIP_PREFLIGHT=1` the next step, *Enabling APIs*, failed on
  Google's `FAILED_PRECONDITION … UREQ_PROJECT_BILLING_NOT_FOUND` and the script translated it:
  `Enable billing on the project (https://console.cloud.google.com/billing), then run the command again.`
  Still nothing created: no service accounts, no workload identity pool, none of the Launchpad APIs enabled.
- So the WIF token exchange itself could not run on this project (it needs the APIs the enable step gates). The
  keyless exchange was proven for real on AWS instead. Billing was NOT enabled, per the brief.

### 00:20–00:40 IST: first app on AWS; two more product bugs

- PASS (UI): *Deploy an application* → repository `https://github.com/MohamedAklamaash/launchpad` (public), branch
  `main`, Dockerfile `examples/hello-launchpad/Dockerfile`, build context `examples/hello-launchpad`, Small
  (0.25 vCPU / 0.5 GB), port 8080, infrastructure `rege-aws` → app `hello-aws` `01a2bdfe-5b4c-734b-a685-461e73b4c5aa`.
  The repo list said *"GitHub no longer accepts the stored token … You can still paste the repository URL"*
  (expected: the seeded user has no GitHub login).
- BUG (product, fixed in PR): the first deploy FAILED with `GitHub API returned status 401 resolving
  MohamedAklamaash/launchpad@main` + hint `source_fetch_failed`. The stored token (a placeholder here; a revoked or
  expired token for a real user) was sent to GitHub, which answers 401 even for a **public** repository that needs
  no token. Fix: `aws/github_source.py` retries once anonymously when a stored token is rejected (commit resolve and
  tarball download), private repos still get "not found or no access". Test-stack workaround: dropped the
  placeholder token from the user mirror row, then *Retry*.
- PASS: retry → BUILDING → **CodeBuild build `infra-01a2bded-0fd1785d-build:1bfbb636-…` SUCCEEDED in the
  customer's account** (BUILD_GENERAL1_MEDIUM, started 18:54 UTC, source from the public repo, image pushed to the
  infra's ECR) → DEPLOYING on ECS.
- BUG (product, fixed in PR): creating an app on the **BYO Kubernetes** infrastructure answered 409
  `platform_aws_not_configured` ("Platform AWS is not configured … AWS accounts cannot be connected"). 
  `require_accepts_changes` demands the legacy platform AWS keys for every infrastructure that is not keyless
  **AWS**, so on a keyless production host (no platform keys, by design) no GCP/Azure/BYO app can be created or
  deployed. Fix: only AWS infrastructures on external_id trust need the platform keys.

### 00:35–00:50 IST: live URL, logs, redeploy; database pre-check bug

- PASS: **live URL** `https://d1oyxwp70u7kxj.cloudfront.net/hello-aws/` → HTTP/2 200 via CloudFront (`x-cache: Miss`,
  `server: nginx` = the routing sidecar), page shows `hello-launchpad`, `Version v1`, region `us-east-2`, the container
  name. Dashboard shows *Live URL · CloudFront* with Open / Copy URL (screenshot `shots/08-app-live.png`).
- PASS: runtime logs through the API (`/applications/{id}/logs`): `hello-launchpad v1 listening on 0.0.0.0:8080` and the
  health-check request lines. Build logs through the API: the CodeBuild phases, `FROM public.ecr.aws/docker/library/
  python:3.12-alpine@sha256:…`, the pushed digest, all phases SUCCEEDED.
- PASS: **redeploy with a config change**: env `APP_MESSAGE="deployment two via Launchpad"` (PATCH update) +
  Deploy → QUEUED → BUILDING → DEPLOYING → ACTIVE in ~2.5 min; the live page shows the message; two SUCCEEDED
  deployments in history.
- BUG (product, to fix): creating a database answered 422 `policy_refresh_required` with
  `denied_actions: rds:CreateDBInstance, rds:CreateDBSubnetGroup, secretsmanager:CreateSecret`, although the role
  holds policy v14 with `rds:*` and `secretsmanager:*` on `*`. `iam_precheck.py` calls `SimulatePrincipalPolicy`
  with no `ContextEntries`; this account's organization SCP denies every region but us-east-2 on
  `aws:RequestedRegion`, and with the key absent the simulator reports **explicitDeny for every action**
  (`ecs:CreateService` simulates as denied too, yet the ECS deploy ran). Any customer behind a region SCP (common)
  can never create a database. Fix: pass `aws:RequestedRegion = infra.region` as a context entry.
- Safety-net TTL left untouched (expires 20:35 UTC): the AWS work is planned to finish before it.

### 00:50–01:15 IST: signed webhook push; merge hold

- PASS: **webhook**: *Generate webhook secret* (API) returned the URL `…/api/webhooks/github/<app id>` and a secret;
  a delivery with a wrong `X-Hub-Signature-256` → 401 `Invalid signature`; `ping` → 200 `pong`; a signed `push` to
  `refs/heads/main` with `after=31930f29` (the commit just merged to main) → 202 `accepted`, and the app recorded
  `last_webhook_result=deployed`.
- The deploy it queued first FAILED again with the GitHub 401: my earlier workaround (dropping the placeholder token in
  the application-service mirror) had been undone because my API helper re-minted the session through
  `upsertUser`, which re-stores the placeholder token and re-syncs the mirror. Dropped it in auth-service and the
  mirror, switched the helper to `POST /auth/refresh`, *Retry* → deployment 3 (`31930f2`) ACTIVE at 19:12 UTC.
  Three SUCCEEDED deployments in history. (PR #461 is the real fix.)
- Rollback: the first attempt 40 s after the app turned ACTIVE answered 409 *"A deployment is already in progress"*;
  retried (below).
- lp-final asked all workers to hold merges to main until the RC `31930f29` is verified; acknowledged. #454 had
  already merged (19:00 UTC); #460 (gateway timeout), #461 (GitHub fallback), #462 (non-AWS guard) and #463 (IAM
  pre-check region) stay open with green branch CI. Merging was also refused by this session's tool-permission
  classifier, so merges are for the owner/lp-final in any case.

### 01:15 IST: SEVERE product bug: "Retry" deleted the live ECS service after the next deploy succeeded

- Sequence (worker logs, UTC): 19:02:58 the webhook deploy FAILED at source fetch (401) → 19:09:35 I pressed
  *Retry* → `ApplicationRetryDeployView` enqueued **a cleanup job carrying the app's current `service_arn`**
  (the live service from deployment 2) and a new deploy → the deploy took the app lock first; the cleanup job found
  it locked (*"locked during cleanup, leaving in processing queue for retry"*) → 19:12:03 deployment 3 ACTIVE, lock
  released → 19:12:26 the reaper picked the orphaned cleanup job (*"Reaped 1 orphaned job(s)"*), acquired the lock
  as `cleanup-<worker>`, **scaled `hello-aws-service` to 0 and deleted it**. The dashboard kept saying ACTIVE with
  the live URL while the URL answered **503**; `aws ecs list-services` showed no service. Rollback attempts in that
  window answered 409 "a deployment is already in progress" (the cleanup held the lock).
- Impact: any app that ever failed a deploy and is then retried loses its running service as soon as the retry
  succeeds (or a few seconds later). Recovery here: a plain *Deploy* recreated the service.
- Fix to propose: the retry view must not treat a previously live service as "partial resources" (enqueue cleanup
  only when no SUCCEEDED deployment exists), and `run_cleanup` must re-check the application at execution time
  (skip unless the app is still FAILED/DELETING, and never delete a `service_arn` that a newer deployment owns).
- Follow-up on the cleanup: it waited ~6.5 min for the ECS service to reach INACTIVE, then deleted deployment 3's
  **listener rule** too (19:19:03 UTC) and looped on "TG still in use" (6 attempts); the recovery deploy stayed
  queued behind its lock the whole time. PR #464 (`lp-real-e2e-retry-keeps-live-service`): retry keeps the
  resources of an app that has a SUCCEEDED deployment, and cleanup jobs re-read the row and skip every ARN a newer
  deployment owns (3 tests).
- Because main is on hold, the four open fixes plus #464 are being validated live on this stack with images built
  on the host from branch `lp-rege-stack` (main + #460 #461 #462 #463 #464): `infrastructure-service/-worker`,
  `application-service/-worker`, `gateway-service` as `lp-rege/<svc>:local` through the compose overlay.

### 01:50–02:00 IST: fixed images live; BYO deploy; database creation

- PASS: stack rolled to the locally built fixed images (`lp-rege/*:local`, branch `lp-rege-stack`), all healthy.
  With PR #462's guard the kind app was accepted: `POST /applications/` → 201 `hello-kind`
  `01a2be1b-44c2-7342-8102-6b3031259707`.
- PASS (**on-prem, agent mode, in-cluster build**): BuildKit Job `lp-build-d401caa4…` (`moby/buildkit:v0.18.2-rootless`)
  completed in **27 s**, fetched the context from Launchpad over the public URL, pushed
  `lp-rege-registry:5000/launchpad/hello:hello-kind-31930f29…` to the in-cluster registry (plain HTTP, htpasswd);
  the agent created Deployment (app + `public.ecr.aws/nginx` sidecar), Service and Ingress; rollout complete;
  Launchpad records `http://localhost/hello-kind`; `http://127.0.0.1:28580/hello-kind/` on the host → 200 with
  `hello-launchpad v1`. Deployment history: 1 SUCCEEDED (`31930f2`). Nothing dialed into the cluster.
- PASS: with PR #463's pre-check the database create was accepted: `POST …/databases/` → 202 `regedb`
  `01a2be1b-585c-7b56-b69a-96f2becbf08a` (postgres 17, `db.t3.micro`, 20 GB); RDS shows
  `infra-01a2bded-0fd1785d-regedb` `creating`, single-AZ, engine 17.9.
- NOTE: the dead worker's cleanup lock (`cleanup-0670578e`) outlived its worker for the full lock TTL (~10 min),
  holding the queued recovery deploy of `hello-aws` meanwhile.

### 02:00 IST: recovery with the fixed worker; BYO redeploy and rollback; RDS available

- PASS (fix #464 observed live): after the stale lock expired, the re-run cleanup job **skipped the live service
  and target group**, removed only the stale task-definition revision, then the queued recovery deploy started a
  CodeBuild build (19:30:48 UTC).
- PASS (BYO): redeploy with `APP_MESSAGE="kind deployment two"` → ACTIVE in ~1.5 min, page shows it. Rollback to the
  first deployment → 202, `ROLLBACK` row SUCCEEDED, a new ReplicaSet rolled out (revision 3), but the page still shows
  the message and the Deployment's env still carries `APP_MESSAGE`: see the rollback-semantics note below.
- PASS: RDS `infra-01a2bded-0fd1785d-regedb` reached `available` in ~7 min (db.t3.micro, single-AZ, postgres 17.9);
  Launchpad shows the database ACTIVE with its endpoint host. Deleting it next.

### 02:05–02:15 IST: app and database deletion; three more findings

- PASS: AWS rollback to deployment 1 → `ROLLBACK` SUCCEEDED in ~2 min, image `f742c42` re-pinned without a rebuild.
  Both rollbacks (AWS and kind) keep the application's *current* environment values: the preview endpoint
  discloses `added_keys`/`values_changed` before the user confirms, so recorded as designed, not as a bug.
- PASS: `DELETE /applications/hello-aws` → 204; ECS service, target group and task definitions gone within ~3 min.
  LEFTOVER (minor, cents): the app's CloudWatch log group `/ecs/hello-aws-615897c7-task` survives the app delete
  (the cleanup job never calls `_delete_log_group`); expecting Nuke's tag sweep to remove it.
- PASS: `DELETE …/databases/regedb {confirm_name}` → DELETING → DELETED in ~6 min; RDS instance and subnet group
  gone, Secrets Manager clean. LEFTOVER (by the DB-delete path, ~$0.06/day): a **manual final snapshot
  `lp-final-01a2be1b-585c-7b56-b69a-96f2becbf08a`** (20 GB). docs/TEARDOWN.md says Nuke deletes such earlier final
  snapshots; verified at Nuke time below.
- BUG (product, blocker for BYO/GCP/Azure app deletion): `DELETE /applications/hello-kind` → 204 and the row is gone,
  but the cleanup job failed three times and went to the DLQ: `run_cleanup` calls `create_boto3_session(infra)`
  **before** branching on the Kubernetes runtime, and for a bring-your-own cluster that is an AssumeRole with
  external_id → `PlatformAwsNotConfigured`. The Deployment, Service, Ingress, NetworkPolicies, ConfigMap and build
  Jobs stay in the customer's namespace, and the image tag stays in the registry. Fix to propose: open the AWS
  session only for AWS resources; Kubernetes runtimes clean up through the runtime/cluster transport.

### 02:10–02:20 IST: Delete everything started on AWS and kind; GCP rows deleted

- PASS (UI): infrastructure page → *Settings* dialog → *Danger zone* → **Delete everything**: the dry-run dialog listed
  *Cloud resources (9)*, *Launchpad's access (1)*, *Launchpad's data (2)*, a "Keep database snapshots (they keep
  billing)" checkbox (left unchecked) and the typed confirmation `rege-aws`. Run started 19:41:42 UTC; steps `apps`,
  `custom_domains`, `databases` succeeded at once, `terraform_teardown` running.
  FINDING (UX): the dialog said *"Currently costing $0.00 per day"* and *"cost unknown"* for every one of the 9
  resources, for an infrastructure that bills about $2.50/day (NAT, ALB, IPs): the inventory's cost hints do not
  reach the AWS legacy nuke plan.
- BYO: `GET …/nuke/plan` (dry-run through the agent) answered **504** at the gateway's 10 s timeout (same class as
  PR #460; the plan route is not covered by it); `POST …/nuke {confirm_name: rege-kind}` → 202, run PENDING.
- GCP: `GET …/nuke/plan` on the never-connected infrastructure answered 409 *"connected before keyless access …
  run the Refresh policy command"*, a misleading message for an infrastructure that was never connected (minor);
  `DELETE /infrastructures/{id}` → 204 (rows only, nothing in the cloud), then 404.
- PR #466 (`lp-real-e2e-k8s-cleanup-no-aws-session`): app cleanup jobs take the session from
  `targets.platform_session` (none for BYO/brokered clusters), 2 tests.

### 02:20–02:30 IST: kind teardown complete; AWS nuke stopped by an SCP-denied read

- PASS (**BYO Delete everything**): run COMPLETED → DELETED in ~6 min: `destroy`, `sweep`, `verify`, `revoke_access`,
  `verify_access_revoked`, `purge_data` all success; 16 resources: ingress, service, 2 build jobs, deployment,
  3 network policies, configmap deleted; the `launchpad-deployer` ServiceAccount deleted (revoking Role, RoleBinding,
  token and pull secret); the agent token revoked ("its next poll is refused"); sealed credential, identity and the
  infrastructure row purged. Two **manual** items with exact commands: the namespace (the token is namespace-scoped)
  and Retain volumes.
- PASS (customer script): `delete_k8s_service_account.sh --dry-run` listed only `kube-root-ca.crt` and the default
  ServiceAccount; the real run deleted the namespace; `--verify` → `RESULT: nothing left`, certificate
  `ok: true, leftovers: [], unchecked_scopes: []`; no `launchpad-discovery` ClusterRole. Then `kind delete cluster
  lp-rege-k8s`, the lab registry container and its volume removed. BYO target: **PASS end to end**.
- FAIL (product robustness) **AWS Delete everything stopped at `sweep`** after `terraform_teardown` and `leftovers`
  succeeded (CloudFront, ALB, NAT, target groups gone): the sweep's `tagged_outside_the_tagging_index` probe called
  `ec2:DescribeAddresses` and this account's **organization SCP explicitly denies that action for the role**
  (`p-vdhz2fa4`; the owner's console role may call it). One denied read aborted the whole run (`FAILED`,
  `destroy_failure` email) instead of marking the scope unchecked or asking for access, and `state_backend`,
  `verify` and `deployment_role` never ran. Neither policy v14 nor v15 grants `ec2:DescribeAddresses` either, so
  even without the SCP the sweep would be refused on a fresh account unless the role has it. Completing the AWS
  cleanup customer-side (verify_cleanup.sh + exact removals + delete_aws_role.sh) below.

### 02:25–02:35 IST: AWS cleanup completed customer-side

- `verify_cleanup.sh --regions us-east-2 --cost` (us-east-1 always included) after the failed sweep: `RESULT: nothing
  billable left. 5 free leftover(s)`: a subnet (already gone when I tried), the lock table, the role, the live
  host's OIDC provider (not mine; untouched) and the state bucket. The RDS final snapshot had been deleted by the
  nuke's `databases` step. FINDING: the verifier lists the hardcoded issuer `launchpad1.aklamaash.me` as "keyless
  trust" and did not list this run's provider `18-218-113-216.sslip.io`; it also did not list the empty ECS cluster
  `infra-01a2bded-0fd1785d-cluster` or the app log group `/ecs/hello-aws-615897c7-task` that were still there.
- Manual removals by exact id (owner CLI): ECS cluster → INACTIVE; log group deleted (the build and Container
  Insights log groups were already gone); DynamoDB lock table → DELETING; state bucket
  `launchpad-tf-state-797781631637-us-east-2` emptied (13 delete markers) and deleted.
- `delete_aws_role.sh` (LAUNCHPAD_EXPECTED_ACCOUNT_ID=797781631637): detached and deleted `LaunchpadDeploymentPolicy`,
  deleted `LaunchpadDeploymentRole`, **deleted the IAM OIDC provider `18-218-113-216.sslip.io`** (the run's random
  issuer); only the live host's `launchpad1.aklamaash.me` provider remains, as before the run.
- Launchpad side: `DELETE /infrastructures/rege-aws` → 204 and the row went to DESTROYING (a destroy run with no role
  left to assume; this stack is torn down at the end anyway).


## Summary

### What the owner asked for, and what happened

- **Setting the terminal command → launching apps → deleting apps → nuking infra**, end to end, for real, on AWS and
  on a bring-your-own cluster: done. GCP exercised up to the billing wall (the product stopped itself, correctly).
  Azure blocked by a disabled subscription.
- Every step was driven the way a user does it: the dashboard wizard (provider, account, region, compute, TTL), the
  copied setup command run in the real cloud shell context (laptop with the owner's AWS profile / gcloud / kubectl),
  the application form, the connect page's "No, it is private" switch, Settings → Danger zone → Delete everything
  with the typed confirmation. API calls were used for the second app and for polling.

### Timings observed (UTC, 2026-12-28)

| Stage | Time |
|---|---|
| AWS keyless onboarding callback (incl. one IAM-consistency retry) | 10.3 s |
| AWS provisioning (VPC, NAT, ALB, ECS, ECR, CodeBuild, CloudFront) | ~6 min |
| CodeBuild build of hello-launchpad (BUILD_GENERAL1_MEDIUM) | ~1.5 min build, ~3.5 min queue to ACTIVE |
| Redeploy (rebuild + ECS rollout) | ~2.5 min |
| Rollback (no rebuild) | ~2 min |
| RDS db.t3.micro create / delete | ~7 min / ~6 min |
| AWS Delete everything until the sweep failure | ~6 min (CloudFront, ALB, NAT, ECS service all gone by then) |
| BYO connect (agent) → connection check ACTIVE | ~1 min |
| BYO in-cluster build + deploy | 27 s build, ACTIVE in ~1.5 min |
| BYO Delete everything | ~6 min |

### Bugs found

Fixed in PRs (all green CI on their branches; **left open** because lp-final holds main for the RC `31930f29`;
#454 merged before the hold):

| PR | Bug |
|---|---|
| #454 (merged) | `ttl_hours` on infrastructure create was dropped before being read; the wizard's TTL never applied |
| #460 | gateway 10 s upstream timeout answered 504 to a 10.3 s onboarding callback; the script told the customer to re-run a burned token |
| #461 | a rejected stored GitHub token made public-repo deploys fail with 401; now retried anonymously |
| #462 | non-AWS infrastructures (BYO/GCP/Azure) refused with `platform_aws_not_configured` on a keyless host |
| #463 | database pre-check simulated IAM without `aws:RequestedRegion`; a region SCP made every action read as denied |
| #464 | **SEVERE**: Retry queued a cleanup of the LIVE service and deleted it after the retried deploy succeeded (dashboard kept saying ACTIVE, URL 503, rollback 409) |
| #466 | deleting a BYO app opened an AWS session first → `PlatformAwsNotConfigured`, namespace left full, job in DLQ |

Found, not fixed (for the owner):

1. **AWS Delete everything aborts on one SCP-denied read**: the sweep's `ec2:DescribeAddresses` probe was denied by the
   organization SCP and the run went FAILED at `sweep` instead of marking the scope unchecked / asking for access;
   `state_backend`, `verify`, `deployment_role` never ran. Neither policy v14 nor v15 grants `ec2:DescribeAddresses`.
2. **`mohamedaklamaash/launchpad-k8s-agent` is a private Docker Hub repository**: a customer's cluster cannot pull the
   default agent image. Owner action: make it public (service images are).
3. Delete-everything dialog shows "$0.00 per day" / "cost unknown" for every AWS resource of a ~$2.50/day infrastructure.
4. `verify_cleanup.sh` hardcodes the live issuer `launchpad1.aklamaash.me`, missed this run's provider, the empty
   ECS cluster and the app's log group; app delete leaves `/ecs/<app>-task` log groups behind.
5. `GET …/nuke/plan` for a BYO infrastructure 504s at the gateway's 10 s timeout (same class as #460).
6. `GET …/nuke/plan` on a never-connected GCP infrastructure says "connected before keyless access … run Refresh".
7. A dead worker's deployment lock blocks the app for the full lock TTL (~10 min) after a restart.
8. Rollback keeps current env values (disclosed by the preview); worth a sentence in the dialog.

### Cleanup proof

- AWS: `verify_cleanup.sh --regions us-east-2` (us-east-1 included) → `RESULT: nothing billable left. 1 free
  leftover(s)` = the live host's OIDC provider, which predates this run and was never touched
  (`scratchpad/lp-real-e2e-verify-aws-final.txt`). Tag index still shows the NAT gateway in state `deleted` and
  the ECS cluster in state `INACTIVE` (both gone; index lag). CloudFront: none. ACM us-east-1: 0. CodeBuild: none.
  DynamoDB: none. Tagged VPCs: none. RDS instances/snapshots/subnet groups: 0. Secrets Manager: only the owner's
  other projects' secrets. IAM: `LaunchpadDeploymentRole`, `LaunchpadDeploymentPolicy` and OIDC provider
  `18-218-113-216.sslip.io` deleted by `delete_aws_role.sh`. Relay `i-0e70aa180a320b596` terminated, its volume,
  `sg-0e91dc15b7733933f` and key pair `lp-rege-relay` deleted. The `$10` budget I created was account-wide and
  already over its line from the owner's other projects, so it was deleted again to avoid misleading alerts.
- AWS free objects by name (not covered by the verifier): no IAM role, customer-managed policy or instance profile
  matching `infra-01a2bded`/`launchpad`/`hello-aws` (the Terraform task-execution and build roles went with the
  destroy); no log groups, security groups, ECR repositories, buckets or KMS aliases with those names in
  us-east-2 or us-east-1.
- GCP: `delete_gcp_launchpad.sh --verify` → `RESULT: nothing billable left` (exit 0); no service accounts, pools or
  buckets were ever created; billing stays off.
- Azure: nothing created (subscription disabled).
- Kind: `delete_k8s_service_account.sh --verify` → `nothing left`, certificate `ok: true`; cluster `lp-rege-k8s`
  deleted; registry container and volume removed.
- Test host: compose project `lp-rege` down with volumes and networks; `lp-rege/*` images and the mirrored agent image
  removed; `~/lp-rege` removed; the images this run pulled (`kindest/node`, `cloudflare/cloudflared:2026.12.0`,
  `httpd:2.4.62-alpine`, `registry:2.8.3`) removed, one dangling `kindest/node:<none>` layer left; `lp-final`'s stack
  and the shared `kind` network untouched; 129 GB free.
- Launchpad data: the stack's databases were destroyed with the stack (rows for `rege-aws`'s failed destroy run
  included); the live host was never touched.
- Laptop: cloudflared containers, reverse tunnel, sleep inhibitor and scratch worktrees removed; tokens deleted.

### Cost estimate (list prices, us-east-2)

| Item | Duration | Estimate |
|---|---|---|
| NAT gateway + ALB + 3 public IPv4 (infrastructure baseline) | ~1 h 10 min | ~$0.13 |
| Fargate 0.25 vCPU / 0.5 GB (one task; 4 builds × redeploys) | ~1 h | ~$0.02 |
| CodeBuild general1.medium | 4 builds × ~1 min | ~$0.04 |
| RDS db.t3.micro + 20 GB gp3 | ~22 min | ~$0.01 |
| Final snapshot (deleted by Nuke) | ~5 min | <$0.01 |
| CloudFront, ECR, S3, DynamoDB, CloudWatch, data transfer | | ~$0.03 |
| EC2 relay t4g.nano + public IPv4 + 8 GB gp3 | ~2 h 40 min | ~$0.03 |
| GCP / Azure / kind | | $0 |
| **Total** | | **about $0.30** (budget limit was $10) |

Evidence: screenshots in `scratchpad/lp-real-e2e-shots/` (the four connect-page shots that showed onboarding commands were not committed: their single-use tokens are void, but docs/REAL_RUN.md asks for them to be blurred), the onboarding transcript in
`scratchpad/lp-real-e2e-aws-onboard.log`, verifier outputs in `scratchpad/lp-real-e2e-verify-aws-*.txt`.
