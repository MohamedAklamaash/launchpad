# Launchpad

## Demo

https://www.loom.com/share/881f6c048cf342b6901eef9c8e7aa68a

**Deploy to your AWS account. Keep it if you leave.**

Launchpad builds and ships GitHub apps into infrastructure in your own AWS account. You
grant one IAM role; Terraform builds the network, load balancer, registry and ECS Fargate
cluster through it; pushes to GitHub are built on Launchpad's builders and deployed into
your account. The resources and the AWS bill are yours.

**Status:** early access. Built and tested end to end on simulated AWS; validated on one
real AWS account in us-east-1. No customers yet. Not SOC 2 or ISO certified.

**Cost:** Launchpad is free during this period (no tiers, no payment details). You pay AWS
directly for what runs in your account. We will give notice before any charge is introduced.

## How it works

1. **Run one script in your AWS account.** `app_scripts/create_aws_role.sh` creates
   `LaunchpadDeploymentRole` and `LaunchpadDeploymentPolicy`, then calls Launchpad back.
   It is safe to re-run; re-running it is also how you pick up a newer policy.
2. **Launchpad checks the role.** It assumes the role with an ExternalId equal to your
   infrastructure id, checks the account number, and burns the one-time token.
3. **Terraform builds in your account:** VPC with NAT, ALB, ECR, ECS Fargate cluster
   (EKS when enabled on the deployment), with Terraform state in S3 + DynamoDB there too.
4. **Push to GitHub.** Launchpad builds the image from your Dockerfile with Kaniko on its
   own Fargate builders, pushes it to your ECR and rolls it out.

## Architecture

```
GitHub ──webhook──> Launchpad (control plane, database, build runners, platform DNS)
                        │
                        │ sts:AssumeRole + ExternalId
                        ▼
                    Your AWS account
                      ├─ LaunchpadDeploymentRole
                      ├─ VPC, NAT gateway, Application Load Balancer
                      ├─ ECR (your images), ECS Fargate services
                      ├─ Managed databases, Secrets Manager
                      ├─ Terraform state (S3 + DynamoDB)
                      └─ CloudWatch Logs
```

The role's policy grants `iam:*`, so it is effectively an administrator of the account it
lives in, bounded by the trust policy (one Launchpad IAM user + your ExternalId). Use a
dedicated AWS account. The full policy is in [docs/IAM_POLICIES.md](docs/IAM_POLICIES.md).

## Features

- **Push to deploy** from GitHub, through a webhook signed with a per-app secret.
- **Image builds** on Launchpad's builders: Dockerfile only, private repos, monorepo build
  context. Only the image lands in your registry.
- **Live build logs**; runtime logs and metrics (beta).
- **Rollback** to an earlier release, with a preview.
- **Managed databases:** PostgreSQL 15–17, MySQL 8.0/8.4, Redis 7.1, DocumentDB 5.0.
  Single-AZ, private subnets, credentials in your Secrets Manager. RDS and DocumentDB
  encrypted at rest, Redis TLS in transit. No HA, no backup policy configured.
- **Environment variables** encrypted at rest (Fernet), applied on the next deploy.
- **Custom domains and TLS** (beta).
- **Cost view** from Cost Explorer (estimates on EKS).
- **Evidence pack:** the expected policy against what is actually attached, with drift.
- **Exit export:** Terraform, backend config, inventory, redacted task definitions and
  revocation steps, for the owner.
- **Organizations** with owner, admin, developer and viewer roles.

The public `/security` page tags each feature with how it was proven (real AWS, simulated
AWS, or beta); see `launchpad-frontend/lib/landing-content.ts`.

## Getting Started

See [docs/USER_ONBOARDING_GUIDE.md](docs/USER_ONBOARDING_GUIDE.md) for setup instructions.

## Documentation

- [User Onboarding Guide](docs/USER_ONBOARDING_GUIDE.md) - Step-by-step setup
- [Runtime Logs](docs/RUNTIME_LOGS.md) - Who can read app logs and what is recorded
- [IAM Policies](docs/IAM_POLICIES.md) - AWS permissions setup
- [Deployment Edge Cases](docs/DEPLOYMENT_EDGE_CASES.md) - Troubleshooting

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

For issues, questions, or feature requests, see [docs/](docs/).

## License

MIT — see [LICENSE](LICENSE) for details.

---

**Built for developers who want Heroku simplicity with AWS control.**

---

Copyright © 2026 Mohamed Aklamaash. All rights reserved.