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
  script pinned to `27187300`). Screenshots `shots/01-03`.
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
