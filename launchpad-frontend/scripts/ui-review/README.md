# UI review fixture gateway

Zero-dependency Node 22 stand-in for the Launchpad API gateway, so the dashboard renders populated multi-cloud data without any backend.

- `fixture-gateway.mjs`: HTTP server, port 18080 by default (`PORT=... node fixture-gateway.mjs` to change it). `FIXTURE_VERBOSE=1` logs every request.
- `make-token.mjs`: prints a forged HS256 access token (7 days) and a refresh token, plus the sign-in URL. The gateway imports its identity constants and signer, so keep the two files together.

## Run

```bash
node fixture-gateway.mjs                      # terminal 1
cd launchpad-frontend && NEXT_PUBLIC_API_GATEWAY_URL=http://localhost:18080 pnpm dev   # terminal 2
node make-token.mjs                           # open the printed URL
```

`NEXT_PUBLIC_API_GATEWAY_URL` must be set when `next dev` starts; without it the client calls `http://localhost:8000`. Set `FRONTEND_URL` if the dashboard is not on `http://localhost:3000`, and `node make-token.mjs --personal` signs in to the personal org, which has no infrastructure (empty states).

The URL is `/auth/callback#access_token=...&refresh_token=...`. The callback page stores both tokens, calls `GET /api/user/me`, then goes to `/dashboard`. The frontend reads only `org_id` and `account_id` from the token. Nothing verifies the signature, so any secret works. Org switching (`/api/auth/switch-org`) and `/api/auth/refresh` mint new tokens.

Unknown routes go to stderr as `[fixture-gateway] UNKNOWN <METHOD> <path>` and return a 404 JSON response.

## Pages

| Page | URL |
|---|---|
| Overview | `/dashboard` |
| Infrastructure list | `/dashboard/infrastructures` |
| AWS ECS Fargate, us-east-1, ACTIVE (`production`) | `/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0001` |
| AWS EKS, eu-west-1, PROVISIONING (`robotics-eu`, policy v8 behind v9) | `/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0002` |
| GCP Cloud Run, us-central1, ACTIVE preview (`ml-research`) | `/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0003` |
| Azure Container Apps, westeurope, ERROR (`eu-staging`) | `/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0004` |
| AWS, us-west-2, PENDING onboarding (`warehouse-edge`) | `/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0005` |
| Your Kubernetes cluster, ACTIVE preview (`factory-floor`) | `/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0006` |
| New infrastructure | `/dashboard/infrastructures/new` |
| Applications list | `/dashboard/applications` |
| fleet-api, ACTIVE (prod; 2 DBs, verified and pending custom domain) | `/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0001` |
| telemetry-ingest, DEPLOYING (prod) | `/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0002` |
| operator-dashboard, SLEEPING (prod, auto-deploy paused) | `/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0003` |
| route-planner, BUILDING (GCP; live build logs) | `/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0004` |
| firmware-registry, FAILED (GCP; error banner, no URL) | `/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0005` |
| sim-runner, ACTIVE (GCP) | `/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0006` |
| New application | `/dashboard/applications/new` |
| Settings | `/dashboard/settings` |
| Org members, Acme Robotics (4 members, 1 invitation) | `/dashboard/organizations/0193a4c2-7d10-7b3e-9a41-2f6c8e1d5b01/members` |
| Org members, personal | `/dashboard/organizations/0193a4c2-7d10-7b3e-9a41-2f6c8e1d5b02/members` |

The production infrastructure holds both databases (postgres ACTIVE, redis PROVISIONING) and both custom domains. Every other infrastructure returns empty lists for databases and domains.

## Stubbed or deliberately thin

- `GET /api/infrastructures/{id}/nuke` always returns 404 ("no run yet"). The nuke dialog ignores that error.
- SSE streams send the canned lines, then `event: end` with reason `idle`, and the UI switches to REST polling. Historical build-log streams end with `build_finished`. Runtime log timestamps move every 30 s, so the live view gains a few lines each half-minute.
- Mutations (deploy, sleep, wake, rollback, create, update, delete, invite and so on) return plausible 2xx bodies but change no state. After an action the page shows the same data again.
- `evidence-pack` and `exit-export` return small JSON bodies, not real archives.
- Deployments carry an extra `commit_message` field. The `Deployment` type has no such field, so the UI does not show it.

## Screenshots, axe and CSP (`shots.mjs`)

```bash
cd launchpad-frontend/scripts/ui-review && npm install   # playwright + axe, outside the app's lockfile
NEXT_PUBLIC_API_GATEWAY_URL=http://localhost:18080 pnpm build && pnpm start   # in launchpad-frontend
eval $(node make-token.mjs | grep -E '^(ACCESS|REFRESH)_TOKEN=' | sed 's/^/export /')
ACCESS=$ACCESS_TOKEN REFRESH=$REFRESH_TOKEN BASE=http://localhost:3000 node shots.mjs out /dashboard,/dashboard/infrastructures
```

For each route it captures 375, 768 and 1440 wide in light and dark (`WIDTHS`, `THEMES` override), serves
every document with the production `Content-Security-Policy` from `deploy/ec2/Caddyfile` (plus the
fixture gateway origin in `connect-src`), and prints console errors, horizontal overflow and axe WCAG 2.1
AA violations (at 375 and 1440; `AXE=0` skips). Signed-out pages need no tokens. `wizard.mjs` shows how to
script a multi-step flow.

It launches the full Chromium build (`channel: 'chromium'`) with Chromium's Local Network Access check
off, because the dashboard and the fixture gateway are on different localhost ports; in production they
share an origin.

## Lighthouse (`lighthouse-stack.sh`, `lighthouse.mjs`)

```bash
launchpad-frontend/scripts/ui-review/lighthouse-stack.sh out/lh mobile desktop   # on the test host
```

Builds the frontend, runs the standalone server and this fixture gateway behind a Caddy rendered from
`deploy/ec2/Caddyfile`, so headers, compression and the enforced CSP are production's. Each route runs
`RUNS` times (default 3) with a cold HTTP cache and reports the median scores, FCP/LCP/TBT/CLS and
transfer sizes to `summary-<form>.json`. `/dashboard*` routes run signed in with `make-token.mjs`
tokens. `ROUTES` overrides the list. `launchpad-frontend/scripts/bundle-budget.mjs` (a CI step after
`next build`) is the cheap guard against bundle growth between Lighthouse runs.
