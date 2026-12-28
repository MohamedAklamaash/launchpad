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
