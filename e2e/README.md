# Browser regression suite

Playwright tests that walk the `docs/DEMO.md` click path and the core journeys against a
demo-mode Launchpad (`DEPLOY_ENV=demo`). They run in a real browser and drive the real UI
through the real edge (Caddy with production CSP headers).

Every page the suite opens is checked three ways, and any failure fails the test:
- no `console.error`;
- no failed HTTP request (4xx/5xx), apart from a short documented allowlist in `support/fixtures.ts`: a 401 the client refreshes, and the 404 the live build log returns once a build ends;
- no uncaught exception;
- no CSP violation.

Pages also get an axe-core WCAG 2.1 AA check.

The suite finds elements by role and accessible name; [SELECTORS.md](SELECTORS.md) lists the
names it relies on.

## Run it on the test host (the normal way)

```bash
e2e/stack/run-remote.sh                     # whole suite
e2e/stack/run-remote.sh -g wizard           # anything playwright test accepts
E2E_KEEP=1 e2e/stack/run-remote.sh          # leave the stack up for another run
E2E_HOST=user@host E2E_WORKERS=1 e2e/stack/run-remote.sh
```

**Release candidates.** Check out the RC commit and run:

```bash
E2E_PROJECT=lp-rc E2E_TAG=<short sha> E2E_NET=90 e2e/stack/run-remote.sh
```

This pulls every backend image at that tag. The frontend is built from the checkout instead of
pulled: the published frontend image bakes in the live site's URL, so a test browser using it would
send its API calls to production. `E2E_PROJECT` names the compose project, images and labels, and
`E2E_NET` picks a separate private subnet, so two stacks can run side by side.

`run-remote.sh` does the whole cycle:
1. It syncs this checkout (`deploy/`, `e2e/`, `launchpad-frontend/`) to `~/lp-e2e/repo` on the host.
2. `e2e/stack/up.sh` brings up compose project `lp-e2e`:
   - `deploy/ec2`'s production compose, with the backend images pulled at `:latest` (published on every push to `main`);
   - the frontend built from your checkout;
   - a headless Chrome and a Playwright runner on the edge network.
3. It runs the demo seed.
4. `test.sh` mints one sign-in per worker and runs the suite inside the stack.
5. It copies `playwright-report/` and `test-results/` back to the laptop.
6. It tears everything down, unless you set `E2E_KEEP=1`.

The stack serves `https://launchpad.home.arpa`, a hostname that only exists on its Docker network.
Caddy issues its certificate from Caddy's local CA. The runner trusts that root, so the onboarding
scripts' HTTPS-only callback check passes unchanged. Browser contexts accept the self-signed chain.

Nothing heavy runs on the laptop. The stack refuses to start with less than 6 GB free on the
host (`E2E_MIN_FREE_GB`). It publishes no host ports.

On the host itself:
- `e2e/stack/up.sh` brings the stack up;
- `e2e/stack/test.sh [args]` runs the suite;
- `e2e/stack/down.sh` removes the containers, volumes, networks and the two locally built
  images. It leaves the shared `:latest` images alone.

## Point it at any URL

The target must be a demo-mode deployment. The suite creates infrastructures, databases and
deploys, and it runs onboarding commands only when they are demo (`LAUNCHPAD_MOCK=1`) commands.

```bash
cd e2e && pnpm install
pnpm exec playwright install chromium            # or set E2E_CDP_URL to an existing Chrome
E2E_BASE_URL=https://demo.example.com \
E2E_SIGNIN_URL='https://demo.example.com/auth/callback#access_token=…&refresh_token=…' \
pnpm test --workers=1
```

- `E2E_SIGNIN_URL` is the link `deploy/ec2/demo/seed-demo.sh` writes. It holds one session, so
  run with one worker. For more workers, set `E2E_RAW_SESSIONS_FILE` to a JSON array of
  `{access_token, refresh_token}` pairs instead, one per worker.
- Sessions are switched into `E2E_ORG_NAME` (default `Acme Robotics`) before the run.
- `E2E_API_URL` overrides where the test process itself calls the API. It defaults to
  `E2E_BASE_URL`.
- The onboarding step runs the command with `bash` and `curl` on the machine running the tests.

## Mail and the sign-in, password and invitation suites

The stack runs a mail sink (`e2e/stack/mailsink.py`, service `mailsink`): the notification service
is pointed at it instead of Resend, over implicit TLS with a throw-away certificate the service
trusts through `NODE_EXTRA_CA_CERTS`. Nothing is relayed. The suite reads the captured mail from
`E2E_MAIL_URL` (`GET /messages?to=<address>`); specs that need it skip themselves without it.

`test.sh` also signs in a set of fresh test users the way the GitHub callback does
(`e2e/stack/seed-auth-users.mjs`, written to `.state/raw-auth-users.json`) and issues one of them an
invitation that is already past its expiry. Real GitHub OAuth cannot run on a demo stack, so "signs
in with GitHub" is `/auth/callback#access_token=…` with those tokens.

- `auth-org-invite.spec.ts`: invite by email, signed-out and signed-in invitees, wrong account and the switch-account button, revoked, expired, already a member, network failure and retry.
- `auth-legacy-invite.spec.ts`: the email-and-password invitation: the activation email, setting a password, a wrong or reused link, inviting again.
- `auth-forgot-password.spec.ts`: forgot password in any letter case, wrong code, single-use code and reset session, throttle, lockout cleared, other sessions revoked, an unknown address, a GitHub-only account.
- `auth-change-password.spec.ts`: Settings > Profile > Change password: wrong current password, policy errors, success and session revocation, a GitHub-only account.

To run these against backend code that is not merged yet, build the image yourself and layer a
compose file over the stack with `E2E_COMPOSE_EXTRA=/path/to/extra.yml` (for example
`services: {auth-service: {image: …, pull_policy: never}}`).

## Webhook suite

`tests/webhooks.spec.ts` sends signed GitHub deliveries through Caddy and the gateway to a
disposable app it creates and deletes. It covers ping, a push that deploys once, redelivery and
replay, pushes that must not deploy, the uniform 401, the body cap, a 1100-delivery burst, a paused
auto-deploy, a deleted app, and the dashboard's generate and rotate flow. It runs with the rest of the suite.

Its last case checks that the gateway rate limit still applies to other routes. That case spends
the client's whole window, so it only runs when `E2E_GATEWAY_LIMIT` is set. Run it alone, against a
stack whose `MAX_USER_REQUESTS` is lowered to the same value:

```bash
# on the test host, after the main run
sed -i 's/^MAX_USER_REQUESTS=.*/MAX_USER_REQUESTS=1000/' <project>/repo/deploy/ec2/env/gateway.env
# recreate the gateway, then:
E2E_GATEWAY_LIMIT=1000 E2E_WORKERS=1 <project>/repo/e2e/stack/test.sh tests/webhooks.spec.ts
```

## CI

The full suite needs the whole backend: about 15 services and 6 to 8 GB of images. That makes it
a manual or nightly lane, not a per-PR job. Per PR, CI only typechecks the suite and lists its
tests (`pnpm typecheck && pnpm list-tests`), which catches broken specs cheaply.
