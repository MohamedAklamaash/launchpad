# lp-real-e2e: real end-to-end run across AWS, GCP, Azure and on-prem Kubernetes

Run started 2026-12-28 (IST evening), owner AFK, real infrastructure authorised within the limits in the brief
(total spend under $10, AWS us-east-2 only, GCP gkm-solutions only, no billing enabled, every stage time-boxed,
cleanup has priority over testing).

Stack: separate production-mode Launchpad on test@100.125.20.116, compose project `lp-rege`, images at main
`2718730` (commit 27187300), frontend built from this checkout, public through a Cloudflare quick tunnel.

## Status board

| Target | Result | Notes |
|---|---|---|
| Stack (production mode, quick tunnel, seeded user) | PENDING | |
| A. AWS 797781631637 us-east-2 ECS Fargate keyless | PENDING | |
| B. GCP gkm-solutions (billing off) | PENDING | |
| C. Azure | PENDING | |
| D. On-prem kind (agent mode, in-cluster build) | PENDING | |
| Cleanup proof | PENDING | |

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
