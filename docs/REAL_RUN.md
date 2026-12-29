# The first real run

How the owner shows Launchpad working for real: production mode on
`https://launchpad1.aklamaash.me`, sign-in with GitHub, a real AWS account connected through
CloudShell, Terraform provisioning in that account, a CodeBuild build in that account, an ECS
deploy, a public HTTPS CloudFront URL, real logs, a rollback, and a full destroy.

**Status: this is the plan, not a record.** At the time of writing, nothing below has run against
a real AWS account. Every stage was rehearsed against the Floci emulator (`docs/LOCAL_AWS_EMULATOR.md`),
which cannot prove the items in *What only the real run can confirm*. Record the outcome in
`plan/README.md` once it has run.

## 0. Before the day (owner, once)

1. **A release that contains the real-run work.** The dashboard pins `create_aws_role.sh` to
   `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF`, which `publish.yml` sets to the release commit. A host still
   on an older release hands CloudShell the old script: no account preflight, no
   `LAUNCHPAD_REGION`. So cut a release (`workflow_dispatch`, `services=all`) after the PRs you
   want are on `main`, and check the frontend image's SHA is that release.
2. **Production mode on the live host.** Follow `deploy/ec2/RUNBOOK.md`:
   - §6c `promote.sh <sha> --mode production --purge-demo` moves the demo host to production and
     deletes the demo data (a backup is taken first);
   - §4c the production guard: mock script runs and `is_mock` infrastructures are refused;
   - §4g keyless trust: `LAUNCHPAD_OIDC_ISSUER=https://launchpad1.aklamaash.me` and a sealed
     signing key. With it, the platform needs **no AWS keys of its own**, and the customer's role
     trusts Launchpad's OIDC issuer. Check both `/.well-known/` URLs answer publicly and that
     Cloudflare does not challenge them;
   - in-account builds are the default (`LEGACY_PLATFORM_BUILDER_ENABLED=false`): images build in
     the customer's CodeBuild, so no platform builder account is needed;
   - `check-env.sh` passes, then `doctor.sh` is green.
3. **GitHub.** The OAuth app's callback URL points at the production origin. The secret pasted in
   chat earlier must be rotated first (RUNBOOK §7). Cloudflare must not challenge
   `POST /api/webhooks/github/*`.
4. **The AWS account.** Use a sandbox or personal account, not one with production workloads in
   it. You need administrator access in the console (CloudShell uses your console identity).
   Turn on a **budget alert** first (Billing > Budgets > a $20 monthly cost budget with an
   email alert), so a forgotten resource is caught within a day.
5. **Pick the region.** It cannot be changed after the infrastructure is created. Earlier, this
   account hit an SCP denial in `us-east-1`. Run the preflight on its own first (step 2 below,
   with `LAUNCHPAD_PREFLIGHT_ONLY=1`) to see which regions the organization allows. `us-west-2` and
   `us-east-1` have the lowest prices.
6. **The sample app in your GitHub.** Copy `examples/hello-launchpad` into a new repository you
   own (its README has the commands). It already matches what the deploy expects: a `Dockerfile`
   at the root, port 8080, `GET /` answers 200, and no Docker Hub pulls.

## 1. The run, in order

Times are estimates from the code's timeouts and from the Floci rehearsal. Write down the real
ones as you go, because they are what people will ask about.

| # | Stage | Where | Expected time | What you should see |
|---|---|---|---|---|
| 1 | Sign in with GitHub | dashboard | under 1 min | Dashboard home, your GitHub name |
| 2 | **New infrastructure**: AWS, ECS Fargate, your region, the 12-digit account id | dashboard | 1 min | The setup command, with `LAUNCHPAD_REGION` and keyless `LAUNCHPAD_TRUST_MODE=web_identity` among the exports |
| 3 | Paste the command into **AWS CloudShell** in that account | AWS console | 1–2 min (plus about 1 min to list allowed regions if one is denied) | `Account preflight v1, region …` with PASS lines and a cost line, then the role and policy creation, then "Launchpad was notified" |
| 4 | Provisioning (Terraform in your account: VPC, NAT, ALB, ECS cluster, ECR, CodeBuild project, CloudFront) | dashboard, infrastructure page | 5–10 min | Live provisioning logs, then **Active** |
| 5 | **New application**: the hello-launchpad repo, branch `main`, port 8080, no database (the app runs at the default 0.25 vCPU / 0.5 GB) | dashboard | 1 min | The app page, status Building |
| 6 | Build (CodeBuild in your account) | build logs on the app page | 2–4 min (CodeBuild provisioning about 1 min, then the build) | Docker build output, the image pushed to your ECR |
| 7 | Deploy (ECS service, ALB target healthy, CloudFront) | app page | 3–6 min | **Active** and an `https://….cloudfront.net` URL |
| 8 | Open the URL | browser | CloudFront can take 5–15 min after its creation in step 4 to serve | The hello-launchpad page with Version `v1`, your region, the container name |
| 9 | Runtime logs | app page, logs tab | seconds | `hello-launchpad v1 listening on 0.0.0.0:8080` and request lines |
| 10 | Auto-deploy: generate the webhook secret, add the webhook in GitHub, change `VERSION` to `v2`, push | GitHub + dashboard | 5–10 min | A new deployment from the push, the page shows `v2` |
| 11 | **Roll back** to the `v1` deployment | deployment history | 2–4 min | The page shows `v1` again, with no rebuild |
| 12 | Optional: a custom domain (docs/APP_URLS_AND_DOMAINS.md) | dashboard + DNS | 5–30 min (ACM DNS validation) | HTTPS on your own name |
| 13 | **Nuke** the infrastructure (Settings > Danger zone > Nuke) | dashboard | 15–30 min (disabling and deleting CloudFront is the slowest part) | The run's steps, ending with no leftovers reported |
| 14 | `bash verify_cleanup.sh --cost` in CloudShell | AWS console | 1–3 min | `RESULT: nothing billable left` |
| 15 | Optional: remove the role, if Nuke kept it because another infrastructure uses the account: `delete_aws_role.sh` (the dashboard shows the command) | AWS console | 1 min | Role and policy gone |

Fetch `verify_cleanup.sh` from the same pinned ref as the setup script, or paste it into CloudShell
from the repository (`app_scripts/verify_cleanup.sh`). It only reads.

If a stage fails, the dashboard shows the AWS error with a plain-language reason and next step
(`failure_hint`, shared/errors/hints/aws.json). Fix it in the account, then **Reprovision** or
**Redeploy**. The preflight's FAIL lines and the hint table cover the failures new accounts hit
most often:
- an SCP denying the region or a service;
- CodeBuild concurrency at 0;
- CloudFront not yet enabled for a new account ("Your account must be verified…", fixed by an AWS
  Support case);
- the VPC or Elastic IP quota;
- leftovers from an earlier attempt.

## 2. What it costs while it runs

On-demand list prices from the AWS Price List API, `us-east-1`, fetched 2026-12-16. `us-west-2` is
the same, and `ap-south-1` is 5–25% higher. For one 0.25 vCPU / 0.5 GB app, no database, little
traffic:

| Resource (created by) | Count | Price | Per day |
|---|---|---|---|
| NAT gateway (`vpc` module, already a single NAT) | 1 | $0.045/h + $0.045/GB processed | $1.08 + traffic |
| Application Load Balancer (`alb`) | 1 | $0.0225/h + $0.008/LCU-h | $0.54–0.75 |
| Public IPv4 addresses (NAT EIP, ALB in 2 AZs) | 3 | $0.005/h each | $0.36 |
| Fargate task (app + nginx sidecar in one task) | 0.25 vCPU, 0.5 GB | $0.04048/vCPU-h, $0.004445/GB-h | $0.30 |
| ECS Container Insights (on for the cluster, `ecs` module) | per metric | $0.07–0.30/metric-month | about $0.10–0.30 (not confirmed) |
| CloudWatch Logs | | $0.50/GB ingested | cents |
| CloudFront (default app URL) | 1 | free tier: 1 TB and 10M requests a month; no charge seen for an idle distribution | $0 |
| CodeBuild `BUILD_GENERAL1_MEDIUM` | per build | $0.01/min, no free tier on medium | about $0.03 per build |
| ECR storage, S3 (state, build source, trail logs), DynamoDB lock | | | cents |
| **Total, no database** | | | **about $2.40–2.70/day (~$75/month)** |
| RDS PostgreSQL `db.t4g.micro` + 20 GB, if you add one (plus the master-password secret RDS manages, $0.40/month) | 1 | $0.016/h + $0.115/GB-month | +$0.50 |

**Low-cost profile for the first run:**
- one app at the smallest size (0.25 vCPU, 0.5 GB);
- **no database**;
- `us-west-2` or `us-east-1`;
- a single NAT gateway (already the only option);
- Nuke the same day: a 4-hour showing costs well under $1, and a forgotten weekend about $8.

Container Insights is enabled on every cluster: a baseline cost and an owner decision, not
changed here. The ECS configuration Launchpad renders has no KMS key, no Secrets Manager secret
and no CloudTrail trail: the `security` and `secrets` modules in `infra/aws/` are not used for ECS
infrastructures (checked on the Floci rehearsal, 2026-12-16).

The build project defaults to `BUILD_GENERAL1_MEDIUM`. `general1.small` would be half the
price, and its first 100 minutes a month are free.

## 3. Destroying everything

1. **Nuke** from the infrastructure's Settings > Danger zone. It removes:
   - every application and database, with no final snapshot;
   - custom domains, certificates, logs and every Terraform-managed resource;
   - the Terraform state and the deployment role, when this is the last Launchpad infrastructure in
     the account (otherwise it keeps them and says so).

   It ends with its own leftovers check (`tag:GetResources` on `launchpad:infra`).
2. Run `bash verify_cleanup.sh --cost` in CloudShell. Exit code 0 means nothing billable is
   left, 2 that something billable is, and 3 that a region could not be checked (run it as an
   administrator). It checks every enabled region, and us-east-1 always. Each leftover line gives
   an estimated cost per day and the exact `remove:` command; the RESULT line totals the per-day
   cost. Besides tagged resources it looks for untagged ones: `lp-final-*` DB snapshots, retained
   automated backups, `launchpad-build-*` CodeBuild projects, EKS and Container Insights log groups,
   and the Terraform lock table. Add `--infra-id <id>` for one infrastructure, `--hostnames <h1,h2>`
   for the custom-domain DNS records Launchpad wrote, and `--format json` for a machine-readable report.
   Prices come from `api/cloud_providers/aws/teardown/resources.json`, which is generated into the
   script (`generate.py --write`; CI runs `--check`).
3. Check these by hand in the console. The tagging API can miss them, or they can outlive a destroy:
   - [ ] **CloudFront** (global): no distribution with the infra's tags left Enabled.
   - [ ] **EC2 > Elastic IPs** in the region: none unassociated (an idle EIP still costs $0.005/h).
   - [ ] **VPC > NAT gateways**: none Available.
   - [ ] **EC2 > Load balancers**: none named after the infrastructure.
   - [ ] **ECS > Clusters**: none `*-cluster` from this run.
   - [ ] **RDS**, if you added a database: no instance and no leftover manual snapshot.
   - [ ] **Secrets Manager**, only if you added a database: its RDS-managed master-password secret is
     gone.
   - [ ] **IAM > Roles**: `LaunchpadDeploymentRole` is gone, or kept on purpose; no `*-ecs-task-exec-role` or `*-build-role` left.
   - [ ] **IAM > Identity providers**: no `launchpad1.aklamaash.me` OIDC provider. Nuke of the last
     infrastructure (and `delete_aws_role.sh`) removes it when the setup script tagged it and no role
     still trusts it; Nuke reports `oidc_provider: deleted / kept / absent`. If it is kept, the
     reason says why. It is free; `verify_cleanup.sh` lists it if it is still there.
   - [ ] **S3**: no `launchpad-tf-state-<account>-<region>` bucket (unless another infrastructure uses it).
   - [ ] **Billing > Bills** the next day: the NAT, ELB and Fargate line items stop.

## 4. What to screenshot

Take these in order, with the browser's address bar visible where it matters:
1. The sign-in page, then the dashboard after the GitHub sign-in (production, no demo banner).
2. The new-infrastructure wizard with the region and ECS Fargate selected.
3. The setup command (blur the onboarding token) and CloudShell: the preflight block with its
   PASS lines and cost line, then the success line. If a region was denied, that FAIL output too,
   with the list of allowed regions, since it shows the product catching a real problem.
4. Provisioning logs mid-run, then the infrastructure **Active**.
5. AWS console, same account: the VPC, the ECS cluster, the CodeBuild project, the CloudFront
   distribution. This proves everything is in the customer's account.
6. The app's build logs (CodeBuild output) and the CodeBuild build in the AWS console.
7. The app **Active** with its `https://….cloudfront.net` URL, then the page itself in a browser
   with the padlock visible.
8. Runtime logs.
9. The v2 page after the push, the deployment history, the rollback dialog, and the page back
   on v1.
10. A failure with its plain-language hint, if one happens.
11. Nuke in progress and done, and `verify_cleanup.sh` printing `nothing billable left`.
12. The bill a day later.

## 5. Optional: keyless trust checks

From `docs/KEYLESS_TRUST.md` *What was verified*. Floci's `AssumeRoleWithWebIdentity` accepts any
token, so the STS-side checks have never run anywhere:
1. Both `/.well-known/openid-configuration` and `/.well-known/jwks.json` answer publicly over HTTPS,
   with no Cloudflare challenge.
2. The keyless setup command onboards. The IAM OIDC provider is created without a thumbprint:
   confirm IAM accepts that.
3. Cross-infra denial: a token minted for another infrastructure id is refused by STS on this
   role (AccessDenied).
4. Edit the role's trust policy down to `aud` only. STS still accepts, but Launchpad must refuse
   with "trust policy must pin Launchpad's tokens". Put the trust back with the Refresh command.
5. Optional: key rotation (RUNBOOK §4g, step 5).

## 6. What only the real run can confirm

**Floci rehearsal, 2026-12-16** (origin/main e7247c3, real aws-cli 2.42.3, test host): onboarding
with the preflight, provisioning, deploy of hello-launchpad (build stubbed with a pre-pushed image),
runtime logs, redeploy v2, rollback to v1, Nuke, and `verify_cleanup.sh`, all passed with these
emulator workarounds:
- CloudFront `CreateDistribution` was denied until a test-only `Resource: "*"` policy was added.
  This was a real policy bug: the AWS Service Authorization Reference gives `CreateDistribution`
  no resource type, so v13's `distribution/*` scope could never match. Policy **v14** (#376) grants
  it on `*`. The release you cut must therefore carry v14. Then every infrastructure onboarded
  earlier shows "permissions out of date" and needs the Refresh policy snippet before its
  CloudFront URL can be created.
- CodeBuild `DeleteProject` with a project ARN fails on Floci, which broke the automatic destroy
  and the first Nuke attempt. Deleting the project by name, then retrying Nuke, completed it.
- Rollback needed the documented path-style ECR shim. While the rollback failed, the app showed
  FAILED although v2 was still serving.
- Service Quotas on Floci answers only some quota codes, so most quota checks were SKIPs.

The rehearsal fixed in the preflight:
- the ELB probe's `--page-size` with `--max-items` (the real CLI rejects the pair);
- STS failing in a region that is not enabled was reported as "not logged in";
- KMS and Secrets Manager are optional (only databases use them) and CloudTrail is not checked.

In `verify_cleanup.sh`, an unreadable region now gives exit 3 instead of "clean".

These depend on AWS itself:
- **SCPs and Service Quotas.** Floci has neither, so the preflight's FAIL and WARN paths are
  tested only against a stubbed CLI (`app_scripts/tests/test_aws_preflight.sh`), with error text
  from the AWS docs.
- **`policy.json` is enough.** Floci's IAM enforcement is partial, and it uses `tagging:` where IAM
  uses `tag:`. An `AccessDenied` mid-provisioning would be a missing grant, so record it.
- **Keyless STS validation**: the whole of section 5.
- **CodeBuild.** Floci does not run builds, so the rehearsal pushes a pre-built image. Untested
  until now: the build project, its role, the source bucket upload, the image push to ECR, and the
  new-account concurrency limit.
- **NAT egress and security-group filtering**: tasks pulling from ECR and ECR Public through the
  NAT, and the ALB-to-task rules.
- **CloudFront**: distribution creation (and new-account verification), the time to Deployed,
  HTTPS on `*.cloudfront.net`, the origin over HTTP to the ALB, and disable-and-delete time on
  Nuke.
- **ACM and Route53 for custom domains**: the DNS validation record shape differs on Floci.
- **The ALB DNS name and target health checks**: on Floci the ALB name does not resolve.
- **Container Insights and ALB metrics**: none on Floci, so the app page's metrics have never
  shown real data.
- **The cost table above**: compare it with the bill the next day.

## EC2 (Docker host) run, 2026-12-29

One real run of the AWS `ec2` compute target (account 797781631637, us-east-2, keyless, public sample app
`examples/hello-launchpad`, one t3.small, about two hours): connect, provision (the shared network, instance
profile, registry and builder in about two minutes), in-account build, deploy to a per-app instance, URL
answers over HTTP on the instance's public DNS name, CloudWatch logs, in-place redeploy and rollback over SSM
Run Command, stop/start (the public DNS name changes on start, the URL is refreshed), app delete (instance,
security group and log group gone), Delete everything, nothing tagged left. The URL is plain HTTP on the
instance DNS name: an ALB costs more than the instance, an Elastic IP cannot be audited under the account's
service control policy, and CloudFront in front is a follow-up. The tag index still lists a terminated instance
and its volume for a while, so the verify step counts them as leftovers (see the run report).
