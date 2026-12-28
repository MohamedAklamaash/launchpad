# Launchpad

## Demo

https://www.loom.com/share/881f6c048cf342b6901eef9c8e7aa68a

**Deploy to your own cloud account. Keep it if you leave.**

Launchpad builds and ships GitHub apps into infrastructure in **your** cloud account. You run one
script that creates a role for Launchpad there. Through that role Launchpad sets up the network,
compute, registry, an image builder and an HTTPS URL, all in your account, and every push builds
and rolls out there. Launchpad itself is only the dashboard and API: it hosts no apps, builds no
images and holds no DNS zone, certificate or long-lived key for your account.

| Where it deploys | Compute | Status |
|---|---|---|
| **AWS** | ECS Fargate; EKS (when enabled on the deployment) | **GA** |
| AWS | Docker host on EC2 | Preview |
| **Google Cloud** | Cloud Run, GKE Autopilot | Beta |
| Google Cloud | Docker host on Compute Engine | Preview |
| **Azure** | Container Apps, AKS | Beta |
| Azure | Docker host on an Azure VM | Preview |
| **Your Kubernetes cluster** | Your cluster, reached directly or through an outbound agent | GA (agent mode run on a real cluster; direct mode proven on kind) |

**Beta** means live and real-capable, not yet verified on a real account. **Preview** (the Docker host
VMs) means simulated on demo deployments only: there is no real VM runtime yet, so deploys are refused.

**Status:** early access. AWS is built and tested end to end on simulated AWS, and the earlier
platform-builder design was validated on one real AWS account in us-east-1. The in-account pieces
(CodeBuild builds, the CloudFront URL, custom domains in your Route53 zone, keyless trust) are
tested with mocks and a local AWS emulator and have not yet run on real AWS. Every Beta and Preview target is tested against stubbed cloud tools and runs
end to end on demo deployments, where provisioning and deploys are simulated. None of them has run
against a real cloud account yet. An operator can switch Google Cloud, Azure and bring-your-own
Kubernetes to real provisioning and deploys (keyless for GCP and Azure; `docs/MULTICLOUD_REAL.md`),
but the GCP and Azure paths are mock-verified only. Bring-your-own Kubernetes is GA: agent mode has run end to end on a
real cluster (connect, in-cluster build, deploy, URL, logs, redeploy, rollback, delete, Delete everything, verifier
certificate), direct mode is proven on a kind cluster in CI, and real clusters are an operator opt-in. It is also proven on kind in CI,
not yet on a managed cluster.
No customers yet. Not SOC 2 or ISO certified.

**Cost:** Launchpad is free during this period (no tiers, no payment details). You pay your
cloud provider directly for what runs in your account. We will give notice before any charge is
introduced.

## How it works (AWS)

1. **Run one script in your AWS account.** `app_scripts/create_aws_role.sh` creates
   `LaunchpadDeploymentRole` and `LaunchpadDeploymentPolicy`, then calls Launchpad back.
   With keyless trust (the default when the deployment has its OIDC issuer set up) it also
   registers Launchpad as an OpenID Connect identity provider and lets the role trust only
   tokens for your infrastructure. It is safe to re-run; re-running it is also how you pick up
   a newer policy.
2. **Launchpad checks the role.** It signs a 5-minute token for your infrastructure and calls
   `sts:AssumeRoleWithWebIdentity` (older connections: `sts:AssumeRole` with an ExternalId equal
   to your infrastructure id), checks the account number, and burns the one-time token.
3. **Terraform builds in your account:** VPC with one NAT gateway, ALB, ECR, ECS Fargate cluster
   (EKS when enabled on the deployment), a CodeBuild project with its source bucket and log
   group, a CloudFront distribution in front of the ALB (ECS), and the Terraform state in S3 +
   DynamoDB.
4. **Push to GitHub.** Launchpad downloads the commit, puts it in the build bucket in your
   account and starts CodeBuild there, which builds your Dockerfile and pushes to your ECR.
   Launchpad rolls the image out, and the app answers on `https://d<id>.cloudfront.net/<app>`.

What you pay AWS for: the NAT gateway and ALB from the moment an infrastructure exists (plus the
control plane on EKS), then Fargate tasks or EKS nodes, CodeBuild minutes, ECR storage, CloudFront
traffic, CloudWatch logs and any databases you add. See `/docs/concepts#costs`.

Google Cloud, Azure and your own cluster follow the same shape with their own script:
[GCP](docs/ONBOARDING_GCP.md) (service accounts in your project),
[Azure](docs/ONBOARDING_AZURE.md) (a service principal scoped to one resource group),
[Kubernetes](docs/ONBOARDING_KUBERNETES.md) (a namespace-scoped ServiceAccount; its token is
stored sealed with AES-256-GCM).

## Architecture

```
GitHub ──webhook──> Launchpad (dashboard, API, workers, database, OIDC issuer)
                        │
                        │ 5-minute token (sub = infra:<id>) → sts:AssumeRoleWithWebIdentity
                        │ (older connections: sts:AssumeRole + ExternalId)
                        ▼
                    Your AWS account
                      ├─ LaunchpadDeploymentRole (+ the Launchpad OIDC identity provider)
                      ├─ VPC, NAT gateway, Application Load Balancer
                      ├─ CloudFront (HTTPS app URL, custom domains), ACM certificates
                      ├─ CodeBuild project + source bucket, ECR (your images)
                      ├─ ECS Fargate services (or EKS)
                      ├─ Managed databases, Secrets Manager
                      ├─ Terraform state (S3 + DynamoDB)
                      └─ CloudWatch Logs (app and build logs)
```

The AWS role's policy grants `iam:*`, so it is effectively an administrator of the account it
lives in, bounded by the trust policy (tokens from Launchpad's issuer for your infrastructure id;
on older connections one Launchpad IAM user + your ExternalId). Use a dedicated AWS account.
How the keyless trust works and its threat model: [docs/KEYLESS_TRUST.md](docs/KEYLESS_TRUST.md). The full policy is in [docs/IAM_POLICIES.md](docs/IAM_POLICIES.md); the
public `/security` page summarises every provider's grants.

Every provider plugs in through one registry: a catalog entry, an adapter, policy data, an
onboarding script and a demo simulation. The rest of the platform has no per-provider branches.
See [docs/ADDING_A_PROVIDER.md](docs/ADDING_A_PROVIDER.md).

## Features

- **Push to deploy** from GitHub, through a webhook signed with a per-app secret.
- **Image builds** in your own AWS account (a CodeBuild project per infrastructure):
  Dockerfile only, private repos, monorepo build context.
- **Live build logs**; runtime logs and metrics (beta).
- **Rollback** to an earlier release, with a preview.
- **Managed databases** on AWS: PostgreSQL 15–17, MySQL 8.0/8.4, Redis 7.1, DocumentDB 5.0.
  Single-AZ, private subnets, credentials in your Secrets Manager. RDS and DocumentDB
  encrypted at rest, Redis TLS in transit. No HA, no backup policy configured. Google Cloud
  and Azure offer their own engines in Beta.
- **Environment variables** encrypted at rest (Fernet), applied on the next deploy.
- **HTTPS app URLs and custom domains** in your account: a CloudFront URL per ECS environment (EKS keeps its load-balancer URL), custom domains with an ACM certificate and records in your own Route53 zone or shown for you to add (beta, [details](docs/APP_URLS_AND_DOMAINS.md)).
- **Cost view** from Cost Explorer (estimates on EKS, Beta and Preview targets).
- **Evidence pack:** the expected policy against what is actually attached, with drift.
- **Exit export:** Terraform, backend config, inventory, redacted runtime definitions and
  revocation steps, for the owner, per provider.
- **Organizations** with owner, admin, developer and viewer roles.
- **Fair-use quotas:** builds and deploys per user and per organization per hour, with a 429
  that names the quota and when to retry.

The public `/security` page lists every feature and marks the ones in beta; see
`launchpad-frontend/lib/landing-content.ts`.

## Getting Started

Connect an AWS account with [docs/USER_ONBOARDING_GUIDE.md](docs/USER_ONBOARDING_GUIDE.md).

To run Launchpad locally: `cd infra/.docker && docker compose up -d` for the databases and
queues, each Python service's `env.example`, `pnpm install` in `identity-services/` and
`pnpm dev` in `launchpad-frontend/` (see `CLAUDE.md` *Dev environment*). To run the whole stack
in demo mode with seeded data, see [docs/DEMO.md](docs/DEMO.md) and `deploy/ec2/RUNBOOK.md` §4d.

## Documentation

For users:
- [User Onboarding Guide](docs/USER_ONBOARDING_GUIDE.md) - connect an AWS account
- [Connect Google Cloud](docs/ONBOARDING_GCP.md), [Connect Azure](docs/ONBOARDING_AZURE.md),
  [Connect your Kubernetes cluster](docs/ONBOARDING_KUBERNETES.md) - GA (operator opt-in)
- [IAM Policies](docs/IAM_POLICIES.md) - AWS permissions
- [Keyless trust](docs/KEYLESS_TRUST.md) - how the role trusts Launchpad without keys
- [Runtime Logs](docs/RUNTIME_LOGS.md) - who can read app logs and what is recorded
- [Deployment Edge Cases](docs/DEPLOYMENT_EDGE_CASES.md) - troubleshooting

For operators and contributors:
- [Production runbook](deploy/ec2/RUNBOOK.md) - single-host deploy, demo vs production, metrics
- [Ten-minute demo](docs/DEMO.md) - click path on a demo deployment
- [Adding a provider](docs/ADDING_A_PROVIDER.md) - the registry, step by step
- [UI design](docs/UI_DESIGN.md) - design language, components, review checklist
- [Browser regression suite](e2e/README.md) - Playwright on a demo stack
- [Local AWS emulator](docs/LOCAL_AWS_EMULATOR.md) - Floci lane
- [App URLs, DNS and TLS](docs/APP_URLS_AND_DOMAINS.md)
- [Platform DNS isolation](docs/PLATFORM_DNS_ISOLATION.md) (legacy platform zone)
- [Roadmap status](plan/README.md)

## Required Production Frontend Environment Variables

The dashboard renders `curl | bash` snippets that target the onboarding shell
scripts in this repo. To keep that supply chain auditable, production builds
of `launchpad-frontend/` require:

- `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` — commit SHA or signed tag of the ref the
  onboarding scripts are fetched from. Required in production; missing it
  renders a misconfiguration banner instead of an unpinned `main` fetch.
- `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REPO` — GitHub `owner/repo` slug that hosts
  the scripts. Defaults to `MohamedAklamaash/launchpad`; override if you fork.
- `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_BASE_URL` — optional full override. Must be
  `https://` (or `http://localhost` / `http://127.0.0.1` for dev). Bypasses
  the ref/repo composition; useful for staging mirrors.

See `launchpad-frontend/lib/onboarding-scripts.ts` for resolution precedence.

## Support

For issues, questions, or feature requests, open a GitHub issue.

## License

MIT — see [LICENSE](LICENSE) for details.

---

**Built for developers who want Heroku simplicity with control of their own cloud.**

---

Copyright © 2026 Mohamed Aklamaash. All rights reserved.