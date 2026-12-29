# Launchpad Platform — User Onboarding Guide

## Overview

Launchpad deploys your applications into **your own AWS account**, and everything that
serves them lives there too: the network, the cluster, the CodeBuild project that builds your
images, the ECR registry, the CloudFront URL and any custom-domain certificates and records.
Launchpad itself is only the dashboard and API.

Your account never issues Launchpad a long-lived key. Launchpad assumes a role you create and
gets temporary session credentials that expire after at most 2 hours, held only in worker
memory. On a deployment with keyless trust (the default once the operator sets up Launchpad's
OIDC issuer), the role trusts tokens that Launchpad signs for your infrastructure, and no
Launchpad AWS account or IAM user is involved at all. Older connections use ExternalId trust:
a Launchpad platform IAM user, which has long-lived keys in Launchpad's own AWS account,
assumes the role with an ExternalId equal to your infrastructure id.

Onboarding is **mostly automated**: you create an infrastructure in the dashboard,
copy the one-time setup command it generates, run it in a shell with AWS access to
your account, and provisioning starts automatically. You do **not** create IAM users
or paste access keys anywhere.

---

## Prerequisites

- An AWS account (and a shell with credentials/CLI for it — e.g. AWS CloudShell, or
  local `aws` configured for the account).
- A GitHub account.
- A GitHub repository containing a `Dockerfile`.

---

## Step 1 — Sign in to Launchpad

1. Go to the [Launchpad dashboard](https://launchpad1.aklamaash.me/).
2. Click **Sign in with GitHub**.
3. Authorize Launchpad. The GitHub OAuth token (scopes `repo read:org user:email`) lets
   Launchpad read the repos you deploy, including private ones. It is encrypted at rest.
   Launchpad does not create webhooks for you; you add one yourself in Step 6.

---

## Step 2 — Create an Infrastructure

An *infrastructure* is one AWS environment (one VPC/cluster/ALB) that your apps run in.

1. In the dashboard, click **Create Infrastructure**.
2. Fill in:
   - **Name** — e.g. `production`.
   - **AWS Account ID** — your 12-digit account number (e.g. `123456789012`). This is
     verified during onboarding: the setup script must run in *this* account.
   - **Region** — the AWS region to provision in.
   - **Compute target** — **ECS Fargate** (default) or **Kubernetes**. This is fixed at
     creation and cannot be changed later. Kubernetes provisions an EKS Auto Mode
     cluster; see [Choosing a compute target](#choosing-a-compute-target) for the
     trade-offs and cost.
   - **Max CPU / Max Memory** — the total vCPU/GB ceiling shared across all apps in this
     infrastructure (a guardrail so a runaway app can't exhaust the account).
3. Click **Create**.

### Choosing a compute target

- **ECS Fargate** — serverless containers, no cluster to think about, lowest cost.
  The right default for most applications.
- **Kubernetes (EKS Auto Mode)** — a managed EKS cluster in your account; AWS manages
  nodes, autoscaling, load balancing, and upgrades. Choose it if you want
  Kubernetes-native primitives or already operate on EKS. EKS apps are served at
  `http://<alb-dns>/<app-name>`; they don't get the CloudFront URL that ECS apps get yet.

**Cost disclosure for Kubernetes**: the EKS control plane bills roughly **$0.10/hour
(~$72/month)** even when idle, and EKS Auto Mode adds a compute premium on top of the
EC2 capacity it manages, which together cost more than the equivalent Fargate setup.
All of it is billed to **your** AWS account. Provisioning is also slower (~15–20 minutes
vs 5–10 for Fargate).

The infrastructure is created in `PENDING` state and the dashboard shows a
**one-time onboarding token** plus a generated setup command. Nothing has been
provisioned in AWS yet — that starts after Step 3.

> ⚠️ **The onboarding token is shown only once and expires in 24 hours.** Copy the
> command now. If you lose it or it expires, open the infrastructure's page in the
> dashboard and click **Show setup command** for a fresh token (the old one stops
> working). The token is single-use and stored only as a hash on our side — we cannot
> show it again. On a laptop, start the command with a space or run `history -d`
> afterwards so the token stays out of your shell history; CloudShell sessions are
> ephemeral.

---

## Step 3 — Run the AWS setup command

The dashboard generates a **Bootstrap script** snippet. It looks like this (the values
are pre-filled for your infrastructure):

```bash
export LAUNCHPAD_INFRA_ID=<your-infra-uuid>
export LAUNCHPAD_CALLBACK_URL=https://<launchpad-host>/api/infrastructures/onboarding/callback
export LAUNCHPAD_ONBOARDING_TOKEN=<one-time-token>
export LAUNCHPAD_EXPECTED_ACCOUNT_ID=<the-aws-account-id-you-entered>
export LAUNCHPAD_COMPUTE_TYPE=<ecs_fargate|eks>
export LAUNCHPAD_TRUST_MODE=web_identity
export LAUNCHPAD_OIDC_ISSUER=https://<launchpad-host>
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned-ref>/app_scripts/create_aws_role.sh | bash
```

That is the keyless shape. On a deployment without keyless trust, the command exports
`LAUNCHPAD_EXTERNAL_ID`, `LAUNCHPAD_PLATFORM_ACCOUNT_ID` and `LAUNCHPAD_PLATFORM_USER` instead
of the last two variables. Always copy the real command from the dashboard.

Prefer to read it first? Replace the last line with `curl -fsSLO <the same URL>`, then
`less create_aws_role.sh`, then `bash create_aws_role.sh`.

**What your AWS identity needs.** The script checks everything it can before it changes
anything, and prints this list. An administrator has all of it:

`sts:GetCallerIdentity`, `iam:GetRole`, `iam:CreateRole`, `iam:UpdateAssumeRolePolicy`,
`iam:UpdateRole`, `iam:TagRole`, `iam:GetPolicy`, `iam:GetPolicyVersion`,
`iam:ListPolicyVersions`, `iam:CreatePolicy`, `iam:CreatePolicyVersion`,
`iam:DeletePolicyVersion`, `iam:AttachRolePolicy`

With keyless trust, also: `iam:GetOpenIDConnectProvider`, `iam:CreateOpenIDConnectProvider`,
`iam:AddClientIDToOpenIDConnectProvider`, `iam:TagOpenIDConnectProvider`.

An AWS Organizations **service control policy (SCP)**, a permissions boundary, or a
session that **requires MFA** can block these calls even for an administrator; the script
then stops with the AWS `AccessDenied` message instead of carrying on. On your own machine
make sure you are logged in (`aws sso login` or `aws configure`); CloudShell always is.
The script also stops, before changing anything, if you are signed in to a different AWS
account than the one you entered in Step 2.

Run it in a shell that has admin (or sufficient IAM) access to the AWS account you
named in Step 2 — **AWS CloudShell** in that account is the simplest option.

What the script does:

1. Creates the IAM role **`LaunchpadDeploymentRole`** (exact name required) and its trust
   policy, which binds the role to this one infrastructure (a confused-deputy guard; see
   [IAM_POLICIES.md](./IAM_POLICIES.md)):
   - **Keyless:** registers Launchpad's issuer as an IAM OpenID Connect identity provider
     (audience `sts.amazonaws.com`) and lets the role be assumed with
     `sts:AssumeRoleWithWebIdentity` only by tokens whose `sub` is
     `infra:<your infrastructure id>`. Launchpad refuses to use a role whose trust policy
     does not pin `aud` and `sub` with `StringEquals`. How it works and its threat model:
     [KEYLESS_TRUST.md](./KEYLESS_TRUST.md).
   - **ExternalId (older):** allows only Launchpad's platform IAM user to assume the role,
     and only when presenting your infrastructure's `ExternalId`.
2. Attaches **`LaunchpadDeploymentPolicy`** (the permissions Launchpad needs — VPC,
   ECS, ECR, ELB, CloudWatch Logs, S3, DynamoDB, RDS, ElastiCache, Secrets Manager, IAM,
   KMS, plus narrower ACM, Cost Explorer, CloudWatch metrics, CloudFormation, CodeBuild
   (`infra-*` projects), CloudFront and Route53 record grants). With
   `LAUNCHPAD_COMPUTE_TYPE=eks` it also adds EKS statements scoped to the `infra-*`
   clusters Launchpad creates, plus an explicit `Deny` covering everything else. Note
   the policy also grants `iam:*`, so this scoping is a strong default rather than a
   hard boundary — see
   [IAM_POLICIES.md](./IAM_POLICIES.md#eks-permissions-kubernetes-infrastructures).
3. Calls back to Launchpad with your account ID and the onboarding token. Launchpad
   verifies the token and that the account matches, assumes the role to confirm access,
   then **automatically queues provisioning.**

> The script is idempotent and safe to re-run — if the role already exists it refreshes
> the trust policy in place. The callback needs a valid onboarding token (single-use,
> 24-hour TTL): a re-run after the token is consumed still calls back, is rejected with
> a 403, and exits with an error telling you to click **Show setup command** for a new
> one. The "Setup Complete" banner and next steps appear only after Launchpad accepts
> the callback.
>
> To undo it, run [`delete_aws_role.sh`](../app_scripts/delete_aws_role.sh); see
> [Revoking access](./IAM_POLICIES.md#revoking-access).

### What gets provisioned (in *your* account)

**ECS Fargate**: VPC with public/private subnets · one NAT Gateway · ECS (Fargate) cluster ·
Application Load Balancer · CloudFront distribution in front of it (the app URL) · ECR
repository · CodeBuild project with its source bucket, log group and build role · IAM
service roles · S3 + DynamoDB for Terraform state.

**Kubernetes**: VPC with public/private subnets · one NAT Gateway · EKS Auto Mode cluster ·
Application Load Balancer (created by the AWS Load Balancer Controller) · ECR repository ·
CodeBuild project with its source bucket, log group and build role · IAM service roles ·
S3 + DynamoDB for Terraform state.

The CodeBuild project needs IAM policy version 11 and the CloudFront distribution version 12.
An infrastructure onboarded on an older policy gets them after its owner runs the
[refresh script](#keeping-iam-permissions-current--the-refresh-script).

**Status** moves `PENDING → PROVISIONING → ACTIVE` (typically 5–10 minutes for Fargate,
15–20 for Kubernetes). If it ends in `ERROR`, the dashboard shows the reason; fix it and
use **Reprovision**.

---

## Step 4 — Prepare your application

Your repo needs a `Dockerfile`. Two rules make deploys reliable:

- **Listen on `0.0.0.0`** (not `localhost`) and read the `PORT` env var.
- **Respond to `GET /`** with any 2xx–4xx so the load balancer health check passes.

```dockerfile
FROM public.ecr.aws/docker/library/node:18-alpine   # ECR Public avoids Docker Hub rate limits
WORKDIR /app
COPY package*.json ./
RUN npm install --production
COPY . .
EXPOSE 8080
CMD ["npm", "start"]
```

```js
const PORT = process.env.PORT || 8080;
app.listen(PORT, "0.0.0.0");
```

See [DEPLOYMENT_EDGE_CASES.md](./DEPLOYMENT_EDGE_CASES.md) for port/health-check pitfalls.

---

## Step 5 — Create and deploy an Application

1. In the infrastructure, click **Create Application** and fill in:
   - **Name** — used in the app's URL path.
   - **Repository URL** and **Branch**.
   - **Dockerfile path** — default `Dockerfile`.
   - **Machine size** — only on VM (Docker host) infrastructures: pick a machine type (its vCPU and
     memory are shown). Serverless and Kubernetes infrastructures size the app for you: there is no
     CPU or memory field.
   - **Environment variables** — your app's config.
2. The first deployment starts automatically. Status moves
   `CREATED → BUILDING → PUSHING_IMAGE → DEPLOYING → ACTIVE`:
   - **BUILDING** — your infrastructure's CodeBuild project builds the image in your own
     AWS account; Launchpad stages the source in that infrastructure's bucket and streams
     the build log. Builds run on a `BUILD_GENERAL1_MEDIUM` Linux instance with a 30-minute
     timeout, billed per build minute on your AWS bill. A new account's CodeBuild
     concurrency quota can start at 0 or 1; the error then names the quota to raise in
     Service Quotas.
   - **PUSHING_IMAGE** — image pushed to ECR.
   - **DEPLOYING** — on ECS infrastructures, an ECS service and an ALB listener rule are
     created; on Kubernetes infrastructures, a namespace, Deployment, Service and Ingress
     are applied and Launchpad waits for the rollout to become available.
   - **ACTIVE** — reachable at `https://d<id>.cloudfront.net/<app-name>` on ECS (or
     `http://<alb-dns>/<app-name>` on EKS, and on ECS until the policy reaches version 12).
     For your own domain, use **Custom domains** on the app page; see
     [APP_URLS_AND_DOMAINS.md](./APP_URLS_AND_DOMAINS.md).

---

## Step 6 — Auto-deploy on `git push` (optional)

Launchpad can redeploy automatically whenever you push to the tracked branch.

1. On the application page, click **Generate webhook secret**. The dashboard shows a
   **webhook URL** and a **secret** (shown once).
2. In GitHub: **Settings → Webhooks → Add webhook**. Paste the URL and secret, set
   **Content type** to `application/json`, and select **Just the push event**.
3. Pushes to your tracked branch now trigger a deploy. Each delivery is HMAC-verified
   and de-duplicated, so redeliveries/retries won't double-deploy.

Re-generating the secret rotates it (the old one stops working immediately).

---

## Keeping IAM permissions current — the refresh script

Occasionally Launchpad widens the IAM permissions it needs (new AWS features). When
that happens, deployments may start failing with `AccessDenied`. The dashboard's
**Refresh policy script** re-runs the same `create_aws_role.sh` — it re-applies the latest
`LaunchpadDeploymentPolicy` and trust policy in place, no need to recreate anything.

The refresh snippet includes a **per-user API key** so Launchpad can record *who* ran
the refresh, against which account, and when:

```bash
export LAUNCHPAD_INFRA_ID=<your-infra-uuid>
export LAUNCHPAD_CALLBACK_URL=https://<launchpad-host>/api/infrastructures/policy-refresh/callback
export LAUNCHPAD_API_KEY=<generated-key>
export LAUNCHPAD_EXPECTED_ACCOUNT_ID=<the-aws-account-id-you-entered>
export LAUNCHPAD_COMPUTE_TYPE=<ecs_fargate|eks>
export LAUNCHPAD_TRUST_MODE=web_identity
export LAUNCHPAD_OIDC_ISSUER=https://<launchpad-host>
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned-ref>/app_scripts/create_aws_role.sh | bash
```

**Switching an older connection to keyless.** When the infrastructure page shows
**Switch to keyless trust**, its Refresh command is the keyless one above. Running it adds
the identity provider and the keyless trust statement; Launchpad switches only after it has
assumed the role that way, and then removes the ExternalId statement.

Click **Generate API key** next to the snippet to fill in `LAUNCHPAD_API_KEY`. The key
is shown once and stored only as a hash; generating a new one revokes the previous key.
The attribution callback is best-effort — if it can't reach Launchpad the IAM refresh
still succeeded.

After a refresh that raises the policy version, Launchpad updates the environment on its
own and adds what the new version allows (for example the CodeBuild project at version 11 or
the CloudFront URL at version 12).

**On a Kubernetes infrastructure, keep `LAUNCHPAD_COMPUTE_TYPE=eks` in the refresh run.**
The EKS statements are applied only when that variable is set; refreshing without it
re-applies the ECS-only policy and drops them.

---

## Resource Limits

### App size

Apps on ECS Fargate, EKS, Cloud Run, GKE Autopilot, Container Apps, AKS and bring-your-own
Kubernetes are not sized by you: Launchpad runs each at 0.25 vCPU and 0.5 GB (the catalog default,
`MANAGED_DEFAULT_CPU`/`MANAGED_DEFAULT_MEMORY` in `shared/cloud_catalog.py`). The API still accepts
optional `alloted_cpu`/`alloted_memory` on create and update for older clients; apps that already
have values keep them. VM targets (EC2, Compute Engine, Azure VM) take a `machine_size` from the
compute's `machine_sizes` in `GET /api/infrastructures/capabilities`; the vCPU and memory come
from that catalog entry. The infrastructure's `max_cpu`/`max_memory` quota applies on top.

### Infrastructure quota

`max_cpu` / `max_memory` cap the total across all apps in an infrastructure. Example:
with `max_cpu = 4` you can run four 1-vCPU apps, eight 0.5-vCPU apps, or any combination
totalling ≤ 4 vCPU. Raise the limits in infrastructure settings, or delete unused apps.

---

## Monitoring

- **App logs** — CloudWatch log group `/ecs/<app-name>-task`. The dashboard's **Logs** tab
  on an application also tails this (or, on Kubernetes, your pod logs) on demand, for the
  owner, admins and developers, nothing stored — see [RUNTIME_LOGS.md](./RUNTIME_LOGS.md) for exactly what that
  does and does not do with your data.
  App log groups are created without a retention period, so they keep logs until you set
  one in CloudWatch.
- **Build logs** — in the dashboard, on the deployment, read from the CodeBuild log group
  `/launchpad/build/<environment>` in your account, which keeps them for 30 days.
- **Containers** — ECS → Clusters → your cluster → services/tasks.
- **Cost** — everything runs in your account; use AWS Cost Explorer (filter NAT Gateway, ELB,
  ECS/EKS, CodeBuild, ECR, CloudFront, CloudWatch).

---

## Cleanup

- **Delete Application** — removes its ECS service, task definition, target group, and
  ALB listener rule.
- **Delete Infrastructure** — tears down the whole environment (VPC, NAT, ALB, CloudFront,
  ECS/EKS, ECR, CodeBuild, state). You must delete all applications first. A `PENDING`
  infrastructure that was never onboarded can be deleted immediately.
- **Leave but keep everything running** — download the **Exit export** (inventory, the
  Terraform and backend config, redacted task definitions, revocation steps), then use
  **Complete exit**: Launchpad stops deploying to the infrastructure and removes its custom
  domains (records it wrote, certificates, per-domain distributions). Your apps keep serving
  on their CloudFront URL.
- **Revoke Launchpad's access** — run [`delete_aws_role.sh`](../app_scripts/delete_aws_role.sh)
  or delete `LaunchpadDeploymentRole` and `LaunchpadDeploymentPolicy` yourself (clean up
  provisioned resources first). A keyless connection also leaves the Launchpad identity
  provider under IAM → Identity providers; delete it once no other role trusts it.
  See [IAM_POLICIES.md](./IAM_POLICIES.md#revoking-access).

---

## Security model (how your account stays yours)

- **Short-lived sessions on your side.** Launchpad assumes `LaunchpadDeploymentRole` via
  STS; the session credentials expire (at most 2h), live only in worker memory, and are
  never stored or returned through the API.
- **Who can get a session.** Keyless: anyone holding Launchpad's signing key, or controlling
  its domain (and so the published public keys), could mint a 5-minute token for your
  infrastructure; that is the same trust root as the dashboard. ExternalId (older): a
  Launchpad platform IAM user with long-lived keys in Launchpad's account. Keyless trust is
  tested with unit tests, stubbed-CLI tests and a local emulator, not yet on real AWS.
- **The role is broad.** The policy grants `iam:*`, so the role is effectively an
  administrator of the account. Use a dedicated AWS account.
- **Confused-deputy protection.** The trust policy binds the role to your infrastructure:
  `sub = infra:<id>` for keyless, or the platform principal *and* your `ExternalId`. Treat
  the setup command as sensitive while onboarding.
- **Builds stay in your account.** The CodeBuild build role can only write its own log group,
  read its own source bucket and push to your infrastructure's ECR repository. The source
  tarball is deleted after each build and a lifecycle rule removes leftovers after a day.
- **Single-use onboarding token**, hashed at rest, 24-hour TTL.
- **Per-app webhook secrets** with HMAC verification and delivery de-duplication.
- **Network layout** — app tasks run in private subnets without public IPs and reach the
  internet through a NAT gateway in a public subnet. On ECS infrastructures the ALB, also
  in the public subnets, is the public endpoint for your apps. On Kubernetes infrastructures the cluster's own API endpoint is
  also reachable from the internet, but only from the CIDR ranges Launchpad is configured
  with (`EKS_PUBLIC_ACCESS_CIDRS`); provisioning refuses to start if that list is empty or
  contains `0.0.0.0/0`.

---

## Troubleshooting

### Onboarding didn't start provisioning
- Confirm the setup command ran in the AWS account whose ID you entered (it must match).
- Confirm the onboarding token hadn't expired (24h) — if so, click **Show setup command** on the infrastructure page and run the new command.
- Re-run the bootstrap command; it's safe to re-run, and a failed callback prints what to do.

### Provisioning failed (`ERROR`)
- The dashboard shows the reason. Common causes: the IAM role/policy wasn't created
  (re-run the bootstrap script), an unsupported region, or a service quota in your
  account. Use **Reprovision** after fixing.

### Deployments fail with `AccessDenied`, or "no build project in your AWS account yet"
- Run the **Refresh policy script** (re-runs `create_aws_role.sh`) — Launchpad's required
  permissions likely widened since you onboarded. Below policy version 11 there is no
  CodeBuild project yet, so builds can't run until you refresh.

### Application won't deploy or isn't reachable
- See [DEPLOYMENT_EDGE_CASES.md](./DEPLOYMENT_EDGE_CASES.md): port detection, health
  checks on `GET /`, Docker Hub rate limits, and the CloudWatch/ECS debugging checklist.

---

## FAQ

**Do you store my AWS credentials?** No. Launchpad uses temporary STS session credentials
(at most 2-hour lifetime, never stored) and never returns them via the API. With keyless
trust it has no AWS keys at all, only the key it signs 5-minute tokens with. On older
ExternalId connections, the Launchpad platform IAM user that assumes the role has long-lived
keys in Launchpad's own account.

**Does my code or image leave my account?** Launchpad downloads the commit from GitHub and
uploads it to the build bucket in your account; CodeBuild there builds and pushes the image to
your ECR. Launchpad never stores your source or pulls your images.

**Why `sub = infra:<id>` / an ExternalId / an onboarding token?** They prevent anyone else from
binding *your* account to Launchpad and stop a confused-deputy attack on the assume-role.

**Can I use my existing VPC?** Not yet — Launchpad provisions a dedicated VPC for isolation.

**What regions are supported?** Selectable at infrastructure creation (the UI may
restrict the list while the feature stabilizes).

**Can I SSH into containers?** No. Use CloudWatch Logs. ECS Exec is planned.

**How do I update my app?** Push to the tracked branch (with the webhook configured), or
click **Deploy** again in the dashboard.

**Can I deploy databases?** Yes: PostgreSQL 15–17, MySQL 8.0/8.4, Redis 7.1 and
DocumentDB 5.0, created in your account's private subnets with credentials in your
Secrets Manager. They are single-AZ with no high availability and no backup policy
configured. Deleting a PostgreSQL, MySQL or DocumentDB database takes a final snapshot
(Redis does not, and deleting the whole infrastructure skips snapshots).

**What does it cost?** Launchpad is free during this period: no tiers, no payment details.
AWS bills you directly for the resources in your account; the NAT gateway and load balancer
are billed even with nothing deployed (and the control plane on EKS). On top of that you pay for
Fargate tasks or EKS nodes, CodeBuild minutes, ECR image storage (the last 10 images per
repository are kept), CloudFront requests and data out, CloudWatch logs, and any databases. If a charge is ever introduced, we will give notice
before it begins.

---

## Support

- **Security issues** — see [SECURITY.md](../SECURITY.md): problems inside your organization
  go to its owner (shown under **Settings → Organization**); for a platform bug, open a
  detail-free "Security contact request" issue.
- **Scripts** — [`app_scripts/`](https://github.com/MohamedAklamaash/launchpad/tree/main/app_scripts).
- **Contact** — aklamaash78@gmail.com
