# Launchpad on one EC2 host: runbook

Dashboard and API at `https://launchpad1.aklamaash.me`, one origin. **Launchpad needs no AWS account
of its own.** Everything that touches AWS happens in each customer's account, through that account's
role:
- trust is keyless (§4g);
- images build in the customer's account (a CodeBuild project per infrastructure);
- app URLs, DNS and TLS live there too (`docs/APP_URLS_AND_DOMAINS.md`).

The platform AWS account (platform IAM user, platform builder, platform DNS zone) is optional and
legacy: §1, step 7, `aws/PLATFORM-AWS-CHECKLIST.md` and §4f.

Steps marked **APPROVAL** create billable or privileged resources. Do them yourself or
tell the assistant to go ahead; nothing in this repo does them automatically.

## 0. What runs where

| Piece | Where |
|---|---|
| Caddy (TLS, routing) | the only container with published ports (80/443); in tunnel mode, none |
| cloudflared | tunnel mode only: outbound connection to Cloudflare, `edge` network, fixed address |
| frontend, gateway | `edge` network (Caddy can reach only these) |
| everything else | `internal` network, no published ports |
| AWS credentials | none by default. Keyless trust signs tokens with `LAUNCHPAD_OIDC_SIGNING_KEYS` (`infrastructure.env`) |
| legacy platform IAM user keys (external_id trust only) | `application.env` and `infrastructure.env`, commented out unless used |
| DNS writer keys (legacy, §4f) | `dns-writer.env` only, and only when the legacy platform zone is on |

The host needs **no AWS permissions** (no instance profile). IMDSv2 is required with hop
limit 1 so containers cannot reach instance metadata either.

## 1. Before the host exists

1. **No platform AWS account is needed.** Customers connect their own accounts (keyless trust, §4g).
   The issuer is this dashboard's origin, so pick `SITE_ADDRESS` before the first customer connects:
   changing it later breaks every connected infrastructure. The optional legacy pieces (an
   external_id platform IAM user, the platform builder, the platform DNS zone) are covered by step 7.
2. **GitHub OAuth app:** set the callback URL to
   `https://launchpad1.aklamaash.me/api/user/callback`.
3. **Repo variable:** `gh variable set PUBLIC_GATEWAY_URL --body https://launchpad1.aklamaash.me`
   (the frontend image bakes it in at build time; the publish job refuses to push without it).
4. **Docker Hub:** a pull-only access token for the host; CI keeps its own push token.
5. **Email (Resend):** verify the sending domain `notify.aklamaash.me` in Resend (its SPF/DKIM
   records go in Cloudflare DNS) and create an API key with sending access. `notification.env`
   already points at `smtp.resend.com` as user `resend`, from `noreply@notify.aklamaash.me`; put
   the key in `MAIL_APP_PASSWORD`. The transport always uses port 465 with implicit TLS, so the
   host needs outbound 465. Test sends go to `delivered@resend.dev`, which Resend accepts without
   delivering anywhere.
6. **age key pair** for backups (`age-keygen`). Put the private key in your password
   manager; only the public key goes on the host.
7. **Optional, legacy (APPROVAL, platform AWS account):** only for hosts that keep a legacy path.
   - `AWS_DEFAULT_TRUST_MODE=external_id`, or infrastructures connected before keyless trust that
     have not re-run Refresh. These need the platform IAM user.
   - `LEGACY_PLATFORM_BUILDER_ENABLED=true`. This needs `infra/platform-builder`.
   - `LEGACY_PLATFORM_DNS_ENABLED=true`. This needs `infra/platform-dns` (§4f).

   Follow `aws/PLATFORM-AWS-CHECKLIST.md`. A host on the default path skips this step entirely.

## 2. The instance (APPROVAL, about $65/month)

This section describes direct mode. In tunnel mode (§4b) the Security Group opens no web
ports and there is no A record.

- Ubuntu 24.04 LTS, amd64, `t3a.large` (2 vCPU, 8 GB), 50 GB gp3 **encrypted**, an Elastic IP.
- Security Group: 80 and 443 from anywhere; 22 from your IP only (or use SSM Session Manager).
- Metadata options: IMDSv2 **required**, hop limit **1**. No instance profile.
- DLM policy: daily EBS snapshots, keep 7.
- `Cloudflare` DNS (zone `aklamaash.me`): `A launchpad1 -> <Elastic IP>`, **DNS only** (grey cloud).

## 3. Host bootstrap

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 age chrony awscli
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
sudo install -d -m 755 /opt/launchpad/env /opt/launchpad/releases /var/backups/launchpad
sudo rsync -a deploy/ec2/ /opt/launchpad/   # compose, Caddyfiles, init/, *.sh, *.example
```

Log rotation (json-file, 20 MB x 5 per container) is set per service in the compose files, so
the Docker daemon config is never touched; on a host shared with other projects, do not edit
`/etc/docker/daemon.json` or restart Docker (it bounces every container on the box).

Create `/opt/launchpad/.env` from `.env.example` (leave `TAG` as a placeholder; `deploy.sh`
sets it), then for each `env/*.env.example` create `env/<name>.env`, chmod 600, root-owned.
Generate secrets, never reuse one across purposes:

```bash
openssl rand -hex 32                                   # JWT_SECRET, INTERNAL_API_TOKEN, cursor secret
openssl rand -base64 24 | tr -d '/+=\n'                # database / redis / rabbitmq passwords
python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'   # APP_ENVS_ENCRYPTION_KEYS
openssl rand -base64 32                                # GITHUB_TOKEN_ENCRYPTION_KEYS (same value in auth.env and application.env)
```

`auth.env` keeps `JWT_EXPIRES_IN=15m` and `JWT_REFRESH_EXPIRES_IN=30d` from the template;
`check-env.sh` refuses an access lifetime over 1h or not shorter than the refresh lifetime.

Copy these into your password manager **the same day**: `APP_ENVS_ENCRYPTION_KEYS` (losing
it makes every stored app env var unreadable), `GITHUB_TOKEN_ENCRYPTION_KEYS` (losing it makes
stored GitHub tokens unreadable until each user signs in again), `JWT_SECRET`, `INTERNAL_API_TOKEN`, all data
passwords, `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` and `LAUNCHPAD_OIDC_SIGNING_KEYS` (losing either
breaks keyless trust for every connected infrastructure until each customer re-runs the setup script),
and any legacy platform keys you use.

`/opt/launchpad/backup.conf`: `BACKUP_AGE_RECIPIENT=<age public key>` and, optionally,
`BACKUP_S3_URI=s3://<bucket with Object Lock>/launchpad` with a **write-only** credential.
Schedule it with the systemd timer in `systemd/` (nightly 03:00 UTC, catches up after downtime):

```bash
sudo install -m 644 /opt/launchpad/systemd/launchpad-{backup,doctor}.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now launchpad-backup.timer launchpad-doctor.timer
systemctl list-timers 'launchpad-*'
```

Without systemd (a container host), use root cron instead:
`0 3 * * * /opt/launchpad/backup.sh >> /var/log/launchpad-backup.log 2>&1` and
`7 * * * * /opt/launchpad/doctor.sh >> /var/log/launchpad-doctor.log 2>&1`.
Each backup also records per-table counts (`COUNTS.tsv.age`) for the restore drill. Backups keep
the 14 newest directories (nightly and pre-deploy together).

`sudo /opt/launchpad/doctor.sh` prints one OK/WARN line per check: disk, memory and swap,
stopped/unhealthy/restarting containers, container and `/var/log/launchpad-*.log` sizes,
certificate days left, the cloudflared connector (tunnel mode), last backup age and schedule,
whether the last deploy failed, and RabbitMQ queues without a consumer or with a backlog (§8b).
It exits 1 on any WARN.

Easiest: `python3 gen-env.py` (in `/opt/launchpad`) generates every secret consistently and lists
what you still have to supply. Run `./check-env.sh` until it prints `env OK`.

## 3b. A second way in besides SSH (optional, nothing here is on by default)

Deploys are `rsync deploy/ec2/ /opt/launchpad/` then `./promote.sh <sha> --mode production` over
SSH. If port 22 or `sshd` is the only door, losing it means no deploys and no recovery. Add a
second door from the list below, or take the door away from deploys entirely with the pull updater
(§6d). Each option is separate and opt-in; nothing in this repo enables one.

**Tailscale SSH** (no open port, identity from your tailnet login):
1. Install Tailscale from its apt repository (see Tailscale's Ubuntu install page; do not pipe a
   script into `sh` on this host), then `sudo tailscale up --ssh --advertise-tags=tag:launchpad-host`.
2. In the tailnet policy file, add an `ssh` rule: `src` your user, `dst` `tag:launchpad-host`,
   `users` `["root"]` (or a deploy user), `action` `accept` (or `check` for a re-auth prompt).
   With no matching rule Tailscale SSH refuses everyone.
3. From your machine: `ssh root@<tailscale name>`. `rsync -e ssh` works the same way.
4. The tailscale daemon is its own systemd service, independent of `sshd`. Revoke by removing the
   node in the admin console.

**Cloudflare tunnel SSH route** (tunnel mode only, §4b; reuses the existing connector):
1. Zero Trust > Networks > Tunnels > `launchpad` > Public Hostname: `ssh.<your zone>`, service
   `ssh://<edge gateway>:22` (the host as seen from the `edge` network, `172.30.0.1` with the
   default `EDGE_SUBNET`; `sshd` must listen on it, the default `0.0.0.0` does).
2. Zero Trust > Access > Applications: a self-hosted app for `ssh.<your zone>` with a policy that
   allows only your identity. Without it the hostname is open to the internet.
3. Client: `ssh -o ProxyCommand='cloudflared access ssh --hostname %h' root@ssh.<your zone>`.
4. This still needs `sshd` running on the host: it replaces the open port, not the daemon. Close
   the Security Group's port 22 once it works.

**An `sshd` that stays up on a container or VM host** (the failure mode is an `sshd` that does not
come back after a restart):
- VM with systemd: `sudo systemctl enable --now ssh`, plus a restart policy via
  `sudo systemctl edit ssh` with `[Service]` `Restart=always` `RestartSec=5`. Keep
  `PasswordAuthentication no`, `PermitRootLogin prohibit-password` and your key in
  `/root/.ssh/authorized_keys` (`sshd -t` before every restart).
- Container without systemd: run `sshd -D -e` as the container's supervised process, or as a
  sidecar with `restart: unless-stopped`. Put `/etc/ssh/ssh_host_*` and `/root/.ssh` on a persistent
  volume, so a recreated container keeps its host key (your client would otherwise refuse it).
  A cron watchdog (`* * * * * pgrep -x sshd >/dev/null || /usr/sbin/sshd`) is the minimum.
- Test every option from a second machine before you close the first door.

## 4. First release

1. GitHub, Actions, "Publish Docker Images", **Run workflow** with `services=all`,
   `push=true`. Note the release SHA (every image gets the same tag).
2. On the host: `sudo /opt/launchpad/deploy.sh <sha>`. It runs the config checks, a pre-deploy
   backup, pulls, creates the per-service database/Redis/RabbitMQ credentials, migrates,
   brings everything up, applies the (legacy, harmless when unused) DNS writer table grants, and
   runs `smoke.sh`.
3. If the release changed the IAM policy version, confirm the dashboard's *Refresh policy*
   snippet shows the new script ref (the frontend image bakes in `SCRIPT_REF = release SHA`).

If you ever change the edge subnet settings on a running host, `docker compose down` first (volumes survive):
Docker does not rewrite an existing network.

Caddy's first certificate needs the A record to resolve to the Elastic IP and ports 80/443
to be open. **Never `docker compose down -v`**: it deletes `caddy_data` (Let's Encrypt allows
5 duplicate certificates per week) and every database volume.

## 4b. Tunnel mode (Cloudflare Tunnel instead of open ports)

`EDGE_MODE=tunnel` in `/opt/launchpad/.env` adds `docker-compose.tunnel.yml` (`lib.sh` sets
`COMPOSE_FILE`, so `deploy.sh`, `backup.sh`, `smoke.sh` and `docker compose ...` run from
`/opt/launchpad` all pick it up). Differences from direct mode:

| | direct | tunnel |
|---|---|---|
| Host ports | 80/443 open to the world | none (Caddy publishes nothing) |
| TLS | Caddy, Let's Encrypt (ACME needs 80/443 and the A record) | Cloudflare edge; Caddy serves plain `:80` (`Caddyfile.tunnel`) |
| DNS | `A launchpad1 -> Elastic IP`, grey cloud | proxied CNAME to the tunnel, created by Cloudflare |
| Security Group | 80/443 from anywhere | inbound: SSH only (or nothing, with SSM) |
| Client IP | Caddy's peer | `CF-Connecting-IP`, trusted only from cloudflared's fixed address |

Setup (APPROVAL, Cloudflare account):

1. Zero Trust > Networks > Tunnels > *Create a tunnel* > Cloudflared, name `launchpad`.
2. Copy the token from the Docker install command (the value after `--token`). Do not run
   that command. On the host, root only:
   `umask 077; printf 'TUNNEL_TOKEN=%s\n' '<token>' > /opt/launchpad/env/cloudflared.env`
   (or read it from a root-only file instead of pasting it into the shell history).
3. Public Hostname: `launchpad1.aklamaash.me`, service **HTTP**, URL **`caddy:80`** (resolved
   inside the cloudflared container on the compose `edge` network). Remove any old grey-cloud
   `A launchpad1` record first; Cloudflare creates the proxied CNAME.
4. Recommended: SSL/TLS > Edge Certificates > *Always Use HTTPS* on (Caddy also redirects
   `X-Forwarded-Proto: http` from cloudflared), and check that WAF / Bot Fight Mode does not
   challenge `POST /api/webhooks/github/*` (GitHub cannot solve a challenge).
   Webhook requests skip the gateway rate limit (GitHub shares source IPs), so add a Cloudflare
   rate-limiting rule on `/api/webhooks/github/*` instead (for example 300 requests per minute
   per IP, action Block); Caddy caps their bodies at 3 MB.
5. `EDGE_MODE=tunnel` in `.env`, then `deploy.sh <sha>`. `check-env.sh` refuses to deploy
   until the token is a real connector token; `smoke.sh` checks the connector is ready, that
   nothing publishes a port, and that rate limiting keys on the real client IP.

URLs do not change: the dashboard, API and OAuth callback stay
`https://launchpad1.aklamaash.me` and `https://launchpad1.aklamaash.me/api/user/callback`.
Switching an existing host between modes: `docker compose down` (no `-v`), change
`EDGE_MODE`, `deploy.sh <sha>`.

Client IP chain: client -> Cloudflare (sets `CF-Connecting-IP`) -> cloudflared
(`CLOUDFLARED_IP`, default 172.30.0.3) -> Caddy -> gateway. Caddy trusts forwarded headers only
from cloudflared, resolves the client from `CF-Connecting-IP`, and *replaces*
`X-Forwarded-For` with it before proxying (left alone, Caddy appends cloudflared's address and
every user lands in one rate-limit bucket). The gateway keeps `RATE_LIMIT_TRUSTED_PROXY_HOPS=1`
and `FORWARDED_ALLOW_IPS=<CADDY_IP>`.

Cloudflare closes a proxied response that sends nothing for 100 s (error 524), so log streams
need a heartbeat more often than that.

## 4c. Production guard: mock AWS is impossible on this stack

`docker-compose.prod.yml` sets `DEPLOY_ENV=production` (from `/opt/launchpad/.env`, default
`production` when unset) in every process that reads `MODE`: application-service and its worker,
infrastructure-service and its worker, both migrate one-shots, and the legacy dns-writer when its
profile runs. With it:

| Guard | Where | Effect |
|---|---|---|
| `MODE=dev` is a startup error | `shared/mode.py` (`normalize_mode`), at settings import | the container exits; nothing mocks AWS |
| Placeholder platform values (`CHANGE_ME`, `test-*`, `123456789012`, `000000000000`) are a startup error, **only for a legacy path that is on**: external_id as the default trust mode (platform user keys and principal), the legacy platform builder (`PLATFORM_BUILDER_*`), the legacy DNS zone (`PLATFORM_DNS_*`, in the dns-writer) | `enforce_production_guards`, both services and the dns-writer | the default path (keyless trust, in-account builds, customer-account URLs) has no platform values to check; `ALLOW_NO_PLATFORM_AWS=1` exists only for a legacy path whose values are not real yet |
| `AWS_ENDPOINT_URL` (an emulator) is a startup error | same | Floci stays on test hosts |
| Mock-mode script runs (`LAUNCHPAD_MOCK=1`) are refused by both callbacks | `api/views/aws_availability.py` | 400 `mock_script_rejected`, token not burned |
| Demo (`is_mock`) infras cannot be onboarded, provisioned, deployed to, or show costs/metrics | callbacks, worker, `require_accepts_changes`, cost service | 409 `demo_infrastructure`; deleting one removes its rows only (it never existed in AWS) |
| `check-env.sh` | deploy time | refuses `MODE` other than `prod`, legacy-path placeholders (unless `ALLOW_NO_PLATFORM_AWS=1`) and `AWS_ENDPOINT_URL`; any `DEPLOY_ENV` other than `production` needs `LAUNCHPAD_TEST_HOST=1` |

**No platform AWS on the default path.** A host with keyless trust (`LAUNCHPAD_OIDC_*`, §4g),
`SESSION_BROKER_TOKEN` in both Django services, the legacy builder off and the legacy DNS zone off
needs no `AWS_*`, `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN`, `PLATFORM_BUILDER_*` or `PLATFORM_DNS_*`, and
no `ALLOW_NO_PLATFORM_AWS`. Customers connect, build and deploy entirely through their own accounts.

**`ALLOW_NO_PLATFORM_AWS=1`** is needed only for a legacy path that is switched on before its values
are real: external_id trust, the platform builder, or the DNS zone. AWS actions that need those
values are then refused up front (`code: platform_aws_not_configured`). For example, an external_id
infrastructure can't be reached without the platform user's keys. Once the values are real, delete
the flag and redeploy; `check-env.sh` then insists every value of that path is real.

**Flip an existing demo host** (one that ran `gen-env.py --dummy`, `MODE=dev`):

```bash
cd /opt/launchpad
sudo ./set-real-mode.sh          # backs up .env + env/ to /root/launchpad-env-backup-<ts>, sets
                                 # DEPLOY_ENV=production, MODE=prod (ALLOW_NO_PLATFORM_AWS=1 only for a
                                 # legacy path with placeholder values), mode 600, runs check-env.sh
                                 # (restores on failure)
sudo ./deploy.sh <release sha>   # without LAUNCHPAD_TEST_HOST
```

A host that pulls this release's `deploy/ec2` but keeps `MODE=dev` fails `check-env.sh` before
anything restarts. Either flip it as above, or keep it a declared demo host: `DEPLOY_ENV=demo`
in `.env` and `LAUNCHPAD_TEST_HOST=1 ./deploy.sh <sha>`. Rollback to demo mode: copy the backup's
`.env` and `env/` back and deploy with `LAUNCHPAD_TEST_HOST=1` after setting `DEPLOY_ENV=demo`.

## 4d. Demo profile (owner demos on a declared test host)

Demo mode simulates every cloud call: onboarding scripts run with `LAUNCHPAD_MOCK=1`, and
provisioning, deploys, build and runtime logs, metrics and costs are generated. The dashboard
shows the demo banner. Nothing touches a real AWS, GCP or Azure account. It is `DEPLOY_ENV=demo`
plus `MODE=dev` in the Django services, and it needs `LAUNCHPAD_TEST_HOST=1` at every step.

**Flip to demo:**

```bash
cd /opt/launchpad
sudo LAUNCHPAD_TEST_HOST=1 ./set-demo-mode.sh   # backs up .env + env/ to /root/launchpad-env-backup-<ts>,
                                                # sets DEPLOY_ENV=demo and MODE=dev, keeps platform values,
                                                # runs check-env.sh (restores on failure)
sudo LAUNCHPAD_TEST_HOST=1 ./deploy.sh <release sha>
sudo demo/seed-demo.sh                          # the demo organization; see docs/DEMO.md
```

**Back to production:** `sudo ./promote.sh <release sha> --mode production --purge-demo` (§6c).
It backs up, purges, refuses to flip while demo infrastructures remain, flips, deploys and rolls the
whole promotion back on failure. The manual steps it wraps:

```bash
sudo demo/seed-demo.sh --purge                  # deletes the seeded demo infrastructures and apps
sudo ./set-real-mode.sh                         # DEPLOY_ENV=production, MODE=prod
sudo ./deploy.sh <release sha>                  # without LAUNCHPAD_TEST_HOST
```

Demo infrastructures left behind after the flip back are refused on every action (409
`demo_infrastructure`, §4c). Deleting one removes only its database rows.

`check-env.sh` accepts only `DEPLOY_ENV=production` or `demo`; a typo such as `prod` would
otherwise drop the production guard. In demo, application.env and infrastructure.env must agree
on `MODE`: both `dev` (simulated) or both `prod` (the Floci emulator lane,
`docs/LOCAL_AWS_EMULATOR.md`).

## 4f. Legacy platform DNS zone (off by default)

App URLs, DNS and TLS live in the customer's own account, so a host needs no platform DNS
zone, no `dns-writer` process, no `PLATFORM_DNS_*` and no `PLATFORM_BASE_DOMAIN`. With
`LEGACY_PLATFORM_DNS_ENABLED` unset, nothing is written to or awaited from the old zone, and
its ledger (`PlatformDnsRecord`) blocks no infrastructure delete. Apps fall back from
`https://<app>.<label>.<zone>` host URLs to the default URL.

Only a host that must keep serving those hostnames turns it back on:
- `LEGACY_PLATFORM_DNS_ENABLED=true` and the same `PLATFORM_BASE_DOMAIN` in `application.env`,
  `infrastructure.env` and `dns-writer.env` (`check-env.sh` then checks `dns-writer.env`
  like any other file, including its placeholder `PLATFORM_DNS_*` values in production).
- `COMPOSE_PROFILES=legacy-dns` in `.env`, so compose starts the `dns-writer`. It refuses to
  start without the flag.

The writer's Postgres role, Redis ACL user and RabbitMQ user are still created and granted
on every deploy (unchanged and harmless while it is off), so turning it back on needs no
migration. To retire the zone for good, turn the flag on once with the writer running and
delete each remaining infrastructure (its teardown drains the ledger), or run
`sweep_platform_dns` in the writer; then `terraform destroy` in `infra/platform-dns`.

## 4e. Azure: Launchpad's own app (optional, Beta)

Without this, Azure infrastructures use a per-customer client secret. With it, new ones use
Launchpad's multi-tenant app and admin consent (`docs/ONBOARDING_AZURE.md`). Never run against a
real tenant yet: do the *Checklist for the first real run* in that doc first.

1. **Register the app** (APPROVAL: it is a production identity) in Launchpad's own Entra tenant:
   supported account types *Accounts in any organizational directory (multi-tenant)*. Do not add
   API permissions. Add a Web redirect URI
   `https://<dashboard host>/api/infrastructures/consent/callback`.
2. **Make the certificate** on an admin machine, never on the host's shared disk:
   ```bash
   openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj "/CN=launchpad-platform" \
     -keyout key.pem -out cert.pem
   cat key.pem cert.pem > platform.pem && chmod 600 platform.pem
   ```
   Upload `cert.pem` (public part only) to the app's *Certificates & secrets*.
3. **Give the PEM to infrastructure-service**, one of:
   - sealed, in `env/infrastructure.env`:
     ```bash
     docker compose exec -T infrastructure python manage.py seal_azure_platform_certificate < platform.pem
     ```
     and set `AZURE_PLATFORM_CERTIFICATE=<the enc:v1:... it prints>`;
   - from Key Vault: keep the certificate in Key Vault and download it on the host at deploy
     time to a file only the service user can read, for example
     `az keyvault secret download --vault-name <vault> --name <cert> --file /opt/launchpad/secrets/azure-platform.pem`
     followed by `chmod 600` on it. Mount the file into the container and set
     `AZURE_PLATFORM_CERTIFICATE=file:/run/secrets/azure-platform.pem`. Launchpad refuses a file that
     group or others can read.
   Then delete `key.pem`/`platform.pem` from the admin machine (or keep them only in Key Vault).
4. Set `AZURE_PLATFORM_CLIENT_ID=<app id>` and
   `AZURE_CONSENT_REDIRECT_URI=https://<dashboard host>/api/infrastructures/consent/callback`
   (uncomment them in `env/infrastructure.env`). `check-env.sh` checks the three together; outside
   `MODE=dev` a bad id or unreadable certificate stops infrastructure-service at startup.
5. The release must also move `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` to a commit that has the consent
   mode of `create_azure_service_principal.sh`. Until then, the dashboard fetches the old script,
   which ignores the consent variables and connects with a client secret (which Launchpad still
   accepts).
   **Since keyless Azure:** with `LAUNCHPAD_OIDC_*` set (§4g), new Azure infrastructures default to
   `web_identity` (a federated credential on the customer's own app, nothing stored; docs/ONBOARDING_AZURE.md).
   Set `AZURE_DEFAULT_TRUST_MODE=consent` to offer Launchpad's app instead.
6. **Rollback:** `AZURE_DEFAULT_TRUST_MODE=client_secret` makes new infrastructures use client
   secrets again. Already connected consent infrastructures keep using the app, so keep the
   certificate configured while any exist.
7. **Rotation:** upload the new certificate to the app *before* swapping the PEM on the host (Entra
   accepts either while both are registered), redeploy, then remove the old certificate from the app.

## 4g. Launchpad's OIDC issuer (keyless trust)

Customers' AWS accounts trust tokens Launchpad signs (`sts:AssumeRoleWithWebIdentity`), so reaching
them needs no Launchpad AWS keys. Design and threat model: `docs/KEYLESS_TRUST.md`.

1. **Issuer:** `LAUNCHPAD_OIDC_ISSUER=https://<SITE_ADDRESS>` in `env/infrastructure.env`: the
   dashboard origin, no path, port or trailing slash. Every customer's IAM OIDC provider is named
   after this exact host, so **changing it later breaks every connected keyless infrastructure**
   until each customer re-runs the setup script. Caddy serves `/.well-known/openid-configuration` and
   `/.well-known/jwks.json` from infrastructure-service (both Caddyfiles).
2. **Signing key:** `gen-env.py` writes one sealed RSA-3072 key. By hand:
   `docker compose exec -T infrastructure python manage.py seal_oidc_signing_key --generate` and set
   `LAUNCHPAD_OIDC_SIGNING_KEYS=<the enc:v1:... it prints>`. Or keep the PEM in a secret store and
   mount it as a 0600 file: `LAUNCHPAD_OIDC_SIGNING_KEYS=file:/run/secrets/oidc-signing.pem`.
   The sealed form is only as safe as `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS`, which is in the same file.
3. **Check after deploy:** `curl -s https://<SITE_ADDRESS>/.well-known/openid-configuration` shows
   `"issuer": "https://<SITE_ADDRESS>"` and `curl -s https://<SITE_ADDRESS>/.well-known/jwks.json`
   lists one RSA key with only `kty use alg kid n e`. In tunnel mode, Cloudflare must not challenge
   or block these two GETs (WAF / Bot Fight Mode skip rule, the same as for the GitHub webhook).
4. **What it changes:** this is the default. New AWS infrastructures use keyless trust, so neither
   Django service needs `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` or
   `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN`; the templates leave them commented out. Set them (uncomment
   them) only while an infrastructure connected before keyless trust still uses `external_id`. Its
   owner moves it by re-running the dashboard's Refresh command.
   **Rollback:** `AWS_DEFAULT_TRUST_MODE=external_id` (needs the platform user again) makes new
   infrastructures use AssumeRole + ExternalId; keyless ones keep working while the issuer is configured.
5. **Rotation** (the first key signs, every key is published):
   1. Append the new entry: `LAUNCHPAD_OIDC_SIGNING_KEYS=<old>,<new>`; deploy. The new key is now
      published but not used.
   2. Wait at least one day, so every relying party has refetched the JWKS (AWS documents no cache
      lifetime; the endpoints send `Cache-Control: public, max-age=300`).
   3. Swap the order: `<new>,<old>`; deploy. New tokens carry the new `kid`.
   4. After 15 more minutes, drop the old entry; deploy. (A token lives 5 minutes, and IAM accepts it
      up to 5 minutes past `exp` for clock skew.)
   **Compromise:** do steps 1 and 3 at once and drop the old key immediately. Tokens signed with the
   old key stop verifying once AWS refetches the JWKS, and AWS documents no upper bound for that;
   until then a stolen key can mint tokens for any connected infrastructure. Then, as AWS's own
   remediation for an exposed OIDC key says: search CloudTrail in each keyless customer's account for
   `AssumeRoleWithWebIdentity` on `LaunchpadDeploymentRole` during the exposure window (tell
   Launchpad's own calls apart by `sourceIPAddress`, the host's egress IP; not by session name, which
   the caller chooses), and ask
   affected customers to revoke the role's active sessions (IAM console: *Revoke active sessions*),
   which cuts off credentials already issued.

## 4h. Cost safety nets: kill switch, trial mode, deleting everything

Details in `docs/TEARDOWN.md`.

- **Pause the platform** (stops every new provisioning run and deploy; running apps and deleting
  are untouched). Hard stop: set `LAUNCHPAD_KILL_SWITCH=1` (and a `LAUNCHPAD_KILL_SWITCH_REASON`) in
  `infrastructure.env` and `application.env`, then restart both services. At runtime, with
  `PLATFORM_ADMIN_TOKEN` set in infrastructure.env (the image has no curl; the token is read from
  the container's own environment):

  ```bash
  docker compose exec infrastructure-service python -c '
  import json, os, urllib.request
  body = json.dumps({"paused": True, "reason": "runaway spend", "by": "ops"}).encode()
  req = urllib.request.Request("http://127.0.0.1:8003/api/v1/admin/kill-switch/", data=body, method="POST",
      headers={"Authorization": "Bearer " + os.environ["PLATFORM_ADMIN_TOKEN"], "Content-Type": "application/json"})
  print(urllib.request.urlopen(req).read().decode())'
  ```

  `{"paused": false}` resumes; a GET to the same URL reads the state. The gateway does not route
  this endpoint.
- **Trial mode** is off unless a user or an organization sets a timer; the infrastructure worker
  sends warnings and starts the deletion. Tune with `TTL_*` in infrastructure.env.
- **A customer's "Delete everything"** ends with a certificate on the run
  (`GET /api/infrastructures/{id}/nuke`). Leftovers only the customer can remove come with a
  removal command whose script reports back; it needs `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` at or past
  #424.

## 5. Checks `smoke.sh` cannot do (do them once, then after risky changes)

- Log in with GitHub, create an org, invite someone: the email arrives with an
  `https://launchpad1.aklamaash.me/invitations/accept#token=...` link.
- Open a build or runtime log stream for two minutes: the first event arrives in under 2 s
  and it stays connected (no proxy buffering).
- From two networks (home and a phone hotspot), hit `/api/health` past the rate limit from
  one: the other still gets 200 (per-client buckets, `RATE_LIMIT_TRUSTED_PROXY_HOPS=1`).
- CSP is enforced (both Caddyfiles). After a change that loads anything from a new origin,
  click through the dashboard and check the browser console for blocked resources before
  deploying; add the origin to the policy in both files.
- **APPROVAL, real AWS:** create an infra from the dashboard in a throwaway account, run the
  keyless setup script, and confirm:
  - the callback and provisioning;
  - the `https://d<id>.cloudfront.net/<app>` URL;
  - a build in the account's CodeBuild project, and a deploy;
  - a custom domain in a Route53 zone of that account.

  Destroy everything afterwards.
- Restore drill (monthly, and after changing a datastore version): see §6b.
- Rollback drill: `deploy.sh <previous-sha>`, then `deploy.sh <sha>`; smoke passes both times.

## 6. Updating

`deploy.sh <sha>` again. It is idempotent. Migrations must stay backward-compatible, so a
rollback is just the previous tag; only a non-compatible migration needs the pre-deploy dump.
An older release's `manage.py migrate` ignores migrations it does not know, so it runs cleanly on
the newer schema.

`deploy.sh` pulls the new images before it changes `.env`, so a failed pull changes nothing. If
the release fails after its services were recreated (stack unhealthy, dns grants, or smoke), it
puts every service back on the previous tag, re-runs smoke, prints `ROLLED BACK: <new> failed
(<reason>)` and exits 1; `releases/<sha>.failed` records the reason. With no previous tag (first
install) it stops and shows `docker compose ps`. `ROLLBACK_ON_FAILURE=0` leaves a failed release
in place for debugging and prints the manual `deploy.sh <previous>` command.
Set `VERIFY_ATTESTATION=1 GITHUB_OWNER=<owner>` (needs the `gh` CLI) to verify the build
provenance of every image before it runs.

## 6b. Restore drill

`restore.sh <backup dir> <age identity file>` checks `SHA256SUMS`, decrypts the dumps into
throwaway `lprestore-*` containers (own network and volumes, no compose, never the live project),
compares every table and collection count with the counts recorded at backup time, and removes
everything on exit (`KEEP=1` keeps it for inspection). Exit 0 means every count matches.

Run it off the host: the private age key belongs in your password manager, and three extra
datastores need about 2.5 GB of RAM.

```bash
scp -r root@<host>:/var/backups/launchpad/<newest> ./drill/
./deploy/ec2/restore.sh ./drill/<newest> ~/age-key.txt   # identity file from the password manager
```

On a busy host a few rows can land between a dump and its count, so a volatile table (audit
events, webhook state) can differ by a few rows; anything else is a failed drill.

Restoring into the live stack is not scripted and needs the owner. The dumps replay onto
**empty** servers (`pg_dumpall` and `mysqldump` do not drop existing data, so loading them over
live data duplicates rows). It means stopping the stack, starting the datastores on fresh, empty
volumes, loading the dumps the way `restore.sh` does, then `deploy.sh <current sha>`, which
re-applies the per-service credentials and runs smoke. Keep the old volumes until the restored
data has passed the count check; never `docker compose down -v` them first.

## 6c. Promoting a release (and leaving demo mode)

`promote.sh` is the one command for a release candidate. It runs the existing scripts in a fixed
order and gives the whole promotion one rollback path:

```bash
cd /opt/launchpad
sudo ./promote.sh <rc sha> --mode production --purge-demo   # demo host -> production, demo data deleted
sudo ./promote.sh <rc sha> --mode production                 # a production host taking a new release
sudo ./promote.sh <previous sha> --mode production           # planned rollback
```

The phases are preflight, snapshot, backup, demo-data, mode, deploy, edge, seed and doctor. Each
is timed and the summary prints at the end.
- **Preflight** refuses a move whose data choice is missing or unsafe:
  - demo -> production needs `--purge-demo`. `--keep-demo` is refused while any demo
    infrastructure exists, because production refuses those rows on every action.
  - `--purge-demo` on a production stack is refused.
- **Snapshot:** `.env`, `env/` and the Caddyfiles are copied to
  `$PROMOTE_BACKUP_ROOT/launchpad-promote-<ts>/` (default `/root`).
- **Backup:** `backup.sh --prepromote` runs before anything is deleted. A purge is undone only by
  restoring this dump (§6b); a rollback does not bring purged data back.
- **Demo-data:**
  1. `demo/seed-demo.sh --purge` runs while the stack is still in demo mode.
  2. A gate then counts `is_mock` infrastructures, polling for up to `PROMOTE_GATE_SECONDS`
     (default 120), and refuses to flip to production while any remain.
- **Mode:** `set-real-mode.sh` or `set-demo-mode.sh`. Each takes its own backup and restores it if
  `check-env.sh` fails.
- **Deploy:** `deploy.sh <sha>` covers check-env, the pre-deploy backup, pulling every image at one
  tag, migrate, up, dns grants and smoke.
- **Edge:** recreates caddy when the Caddyfile differs from the one caddy was started with
  (`releases/caddy-config.sha256`), then runs smoke again.
- **Seed** (`--seed`, demo only) and **doctor** are reported only. A seed failure or a doctor WARN
  never undoes a release that passed smoke.

**Rollback.** After the flip, any failure in mode, deploy or edge does three things:
1. restores the snapshot's `.env`, `env/` and Caddyfiles;
2. runs `deploy.sh <previous tag>`;
3. recreates caddy.

The stack then runs the previous release in the previous mode. This is needed because
`deploy.sh`'s own rollback reverts only the tag: after a flip, that would leave the old images under
the new mode's env. `ROLLBACK_ON_FAILURE=0` leaves the failed state for debugging.

**After a promotion you keep:** delete the snapshot and the `launchpad-env-backup-*` directories
under `/root` once you are sure. They hold every secret in clear text (mode 700, root-only).

### Rehearsal, 2026-12-11 (test host, throwaway stack)

The stack:
- `COMPOSE_PROJECT_NAME=lp-promote`, direct mode, `SITE_ADDRESS=localhost` (Caddy's local CA).
- Env from `gen-env.py --dummy`.
- Images: previous release `1e2758a`, release candidate `019d8c2`, both full published sets.

It differed from the real host in four ways:
- `LAUNCHPAD_TEST_HOST=1` everywhere (no root, and demo mode needs it).
- `BACKUP_DIR`, `BACKUP_ROOT`, `PROMOTE_BACKUP_ROOT` and `DEMO_SIGNIN_FILE` under the test user's home.
- `SMOKE_CURL_OPTS=--cacert <caddy local root>`.
- `SMOKE_ALLOWED_PORTS` listing the other tenants' ports.

| Step | Command | Result | Time |
|---|---|---|---|
| First install, previous tag, demo | `deploy.sh 1e2758a` | smoke OK once Caddy's local root was trusted | 60 s cold, 37 s re-run |
| RC in demo, seeded | `promote.sh 019d8c2 --mode demo --seed` | released; seed of 3 clouds, 4 apps and 3 databases | 88 s (deploy 55, seed 29, backup 3) |
| Demo -> production, purge | `promote.sh 019d8c2 --mode production --purge-demo` | 3 infrastructures purged, gate 0, MODE=prod everywhere, smoke OK | 64 s (deploy 55, demo-data 5) |
| Forced failure (missing tag) | `promote.sh 0000000 --mode production` | pull failed; env restored, `019d8c2` redeployed, smoke OK | 44 s |
| Planned rollback | `promote.sh 1e2758a --mode production` | older release runs on the newer schema; smoke OK | 56 s |
| Caddyfile change | edit, then `deploy.sh`, then `promote.sh` | `deploy.sh` alone kept the old file; `promote.sh` recreated caddy | edge 6 s |

**Gotchas from the rehearsal:**
- **Bind-mounted Caddyfile.** After an edit that replaces the file (`sed -i`, rsync, most editors),
  `deploy.sh` left caddy running. The container's `/etc/caddy/Caddyfile` still had the old content,
  because a single-file bind mount pins the old inode, and the new header never appeared.
  `up -d` recreates only on a compose-config change. `promote.sh` compares against the hash caddy
  was started with and force-recreates it. With bare `deploy.sh`, run
  `docker compose up -d --force-recreate --no-deps caddy` after any Caddyfile change.
- **The purge leaves the demo owner and orgs.** `seed-demo.sh --purge` removes the seeded
  infrastructures, apps and databases, and their mirrors in application_db and payments_db. The
  user `aklamaash@example.test` and the orgs `Acme Robotics` and `aklamaash` stay in
  `auth_db`. Decide on them before go-live (docs/RELEASE_GO_NO_GO.md).
- **A first install fails smoke on TLS** until the certificate is trusted. On the real host, ACME
  needs DNS pointing at it first; on a test host, trust Caddy's local root. Run the same
  `deploy.sh` again; it is idempotent.
- **Seed failures are not release failures.** In the rehearsal the seed succeeded but could not
  write its sign-in link to `/root` as a non-root user. Before this was made report-only, that
  rolled back a good release.
- **Shared hosts:** another tenant opening a port mid-run fails smoke's
  `host-listens-only-expected`, and the rollback's smoke fails with it. Not an issue on the real host.
- **Doctor on a fresh stack warns about:** no backup timer, disk use, container log sizes (needs
  root), and a short-lived local certificate. These are expected; see the checklist.
- **A Django shell prints the MODE=dev boot warning on stdout.** Parse a marker line, never a bare
  number (the first gate read "2120").

## 6d. Pull-based updater (optional, OFF by default)

Instead of pushing a release over SSH, the host can pull one. `pull-updater.sh` is a script plus a
systemd timer. **Nothing in this repo installs or enables it.** A host that never follows the steps
below does not change; the units also refuse to start without `/opt/launchpad/updater.conf` and
`updater/allowed_signers`.

What one tick does (every 10 minutes):
1. Fetch `POINTER_URL` and `POINTER_URL.sig` over https (size and time capped).
2. Verify the signature against the pinned public key in `updater/allowed_signers`
   (`ssh-keygen -Y verify`, namespace `launchpad-release`). No valid signature, nothing else runs.
3. Parse the pointer strictly (`sha=<7 hex>`, `seq`, `mode=production`, `issued`, `expires`; any other
   line is refused), then require: not expired, `seq` greater than the last applied one, and not a
   `seq` that already failed here.
4. `docker manifest inspect` for all ten images at that sha. If one is missing (the publish job is
   still running) the tick stops and the next one retries.
5. `promote.sh <sha> --mode production`. That is the existing path: snapshot, backup, deploy.sh,
   smoke, edge, doctor, and the whole-promotion rollback on failure. The updater never passes
   `--purge-demo`, never targets demo mode and never sets `ROLLBACK_ON_FAILURE`.
6. Success records `applied_seq`; a failure records `failed_seq` (in `releases/updater.state`), so a
   broken release is not retried every ten minutes. Publish a new pointer with a higher `seq` to
   retry or to move on.

Trust model:
- **Who authorises a release:** whoever holds the private release key, nobody else. Generate it on
  your own machine with a passphrase; it is not a repo, CI or host secret. `publish.yml` and every
  other workflow can build and push images but cannot make a host deploy them, because they cannot
  produce a pointer the host accepts. CI gains no new power over the host.
- **The URL is untrusted.** Host the two files anywhere (release assets, a bucket, the repo). Whoever
  controls that location can withhold updates or replay an old signed pointer, not forge one. Replay
  is bounded by `seq` (an applied or older `seq` is ignored) and `expires` (default 72 h).
- **Rollback** is a new pointer: sign the previous sha with the next `seq`.
- **Not covered:** the updater deploys images, not scripts. `/opt/launchpad/*.sh`, the compose files
  and the Caddyfiles change only when you rsync them. A release that needs newer `deploy/ec2` files
  must be rsynced first.
- A pointer names a sha tag, not an image digest. For build provenance on every pull, add
  `export VERIFY_ATTESTATION=1` and `export GITHUB_OWNER=<owner>` to `updater.conf` (needs the `gh`
  CLI on the host; `deploy.sh` then verifies attestations).

Set up (APPROVAL: this gives a key the power to deploy to production):
```bash
# On YOUR machine, once:
ssh-keygen -t ed25519 -f ~/.ssh/launchpad-release -C launchpad-release
printf 'launchpad-release %s\n' "$(cut -d' ' -f1,2 ~/.ssh/launchpad-release.pub)" > allowed_signers

# On the host (root):
install -d -m 755 /opt/launchpad/updater
install -m 644 -o root allowed_signers /opt/launchpad/updater/allowed_signers
printf 'POINTER_URL=https://<where you publish>/release-pointer\n' > /opt/launchpad/updater.conf
/opt/launchpad/pull-updater.sh --dry-run          # verifies and checks images, changes nothing
install -m 644 /opt/launchpad/systemd/launchpad-updater.{service,timer} /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now launchpad-updater.timer
journalctl -u launchpad-updater -n 50
```
Publish a release (your machine, after `publish.yml` finished for the sha):
```bash
deploy/ec2/sign-release.sh <7-char sha> <next seq> ~/.ssh/launchpad-release --out ./out
# upload out/release-pointer and out/release-pointer.sig next to each other at POINTER_URL
```
Turn it off: `systemctl disable --now launchpad-updater.timer`, and `rm /opt/launchpad/updater.conf`.
Manual `deploy.sh` and `promote.sh` still work at any time. All of them (and the updater) take
`releases/deploy.lock`, so two never overlap: the loser exits 75, and the updater tries again on the
next tick. Without systemd, run `pull-updater.sh` from root cron every 10 minutes with its output
redirected to `/var/log/launchpad-updater.log`.

## 7. Rotating

Edit the value in `env/data.env` and the dependent service env, run `check-env.sh`, redeploy:
`deploy.sh` re-applies Postgres, Redis and RabbitMQ credentials every run. MySQL's
user is created on first init only; rotate it with `ALTER USER`. The Mongo user is re-applied every deploy.

`GITHUB_TOKEN_ENCRYPTION_KEYS` (GitHub OAuth tokens, AES-256-GCM): prepend a new key
(`openssl rand -base64 32`) in **both** `auth.env` and `application.env`, keeping the old one after
it; redeploy; run `docker compose exec auth-service node dist/scripts/backfill-github-tokens.js`
(reseals every row under the new key and republishes it to the mirrors; idempotent); then drop
the old key and redeploy. The same command is the one-time backfill for rows written before
encryption shipped.

`PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` (`infrastructure.env` only; seals customer credentials: an
Azure client secret, a bring-your-own Kubernetes ServiceAccount token and registry password): same
key format. `gen-env.py` generates it; `check-env.sh` requires it once `REAL_PROVISIONING_PROVIDERS`
lists a provider (`byo` turns on bring-your-own Kubernetes; list it in both `infrastructure.env`
and `application.env`), and infrastructure-service refuses to start with such a list and no valid key. To rotate, prepend a new key and keep the old one after
it: sealed rows stay readable. There is no reseal command yet, so keep every old key in the list
(known gap). Losing every key makes the stored credentials unreadable, and an onboarded
infrastructure cannot re-onboard: its owner would have to create a new one.

## 8. Known gaps, accepted for v1

- The Django web services run gunicorn with gthread workers. An open SSE log stream holds
  one thread for up to 10 minutes. Each application-service worker refuses a new stream (503,
  `Retry-After: 5`) once it holds `LOG_STREAM_MAX_PER_PROCESS` of them: by default its
  `GUNICORN_THREADS` minus a quarter (at least 4), so 24 of 32. That keeps threads free for
  ordinary requests and the healthcheck; without it, 34 streams on a 32-thread pool stalled
  `/health` in a local test. More concurrent streams need more threads
  (`APPLICATION_GUNICORN_THREADS` in `/opt/launchpad/.env`) or an async worker.
  Across all workers, `LOG_STREAM_MAX_GLOBAL` (default 40, Redis-counted) caps open streams the
  same way. Each stream re-checks the caller's access every `LOG_STREAM_AUTHZ_RECHECK_SECONDS`
  (30) and ends at the access token's `exp`, so a removed member's stream closes within
  30 seconds rather than running to the 10-minute limit.
- The AMQP consumers run only in the `*-worker` containers (`AMQP_CONSUMERS_ENABLED=false`
  on the web services). If a worker container is down, its events wait in their durable
  queues until it is back.
- Operational metrics: application- and infrastructure-service serve `GET /api/v1/metrics/`
  (Prometheus text, `launchpad_*` gauges: apps, environments and databases by status, infras by
  provider and compute type,
  deployments in the last hour, Redis work-queue and DLQ lengths, open log streams, AMQP
  dead letters, and per-queue AMQP consumer liveness that the workers report through Redis,
  see §8b). They are computed from Postgres/Redis/RabbitMQ on each scrape, so every
  gunicorn worker answers the same. The endpoint is off (404) until `METRICS_TOKEN` is set,
  the same value in `env/application.env` and `env/infrastructure.env` (`check-env.sh`
  compares them); it takes `Authorization: Bearer <token>` and is not routed by the gateway.
  `doctor.sh` reads it inside each container and warns on dead letters, DLQ jobs, a queue
  above `DOCTOR_QUEUE_MAX` (20), a disconnected or silent consumer, or a gauge it could not read. To scrape it, put the token in
  `prometheus/metrics-token` and add `prometheus/docker-compose.prometheus.yml` to
  `COMPOSE_FILE` (Prometheus on the `internal` network, no published port).
- RabbitMQ permissions are per queue and exchange, not per routing key: a compromised service
  could still publish a forged event onto a shared exchange.
- An org event that a consumer cannot apply (malformed, unknown routing key, an organization
  that never materialized, a non-transient database error) is moved to that consumer's
  dead-letter queue, `<service>.org-events.dlq`, instead of being dropped. Inspect it with
  `docker compose exec <service> python manage.py inspect_dlq --org-events` (application-,
  infrastructure- and payment-service), then `--replay` once the cause is fixed or `--purge`.
  Independently, auth-service re-announces every organization and membership through its
  outbox every `ORG_RECONCILE_INTERVAL_HOURS` (default 6), so a lost or dead-lettered event is
  corrected on the next pass; `pnpm --filter auth-service reconcile:orgs` runs one now.
  An org DLQ that refills every few hours usually means an organization in auth-service has
  no active owner membership (the reconcile pass logs it as inconsistent): its members are
  re-announced, but a service that never mirrored the org dead-letters them.
- Redis and Postgres/MySQL/Mongo credentials are per service, but all containers share the
  `internal` network.
- No log shipping: `docker compose logs`, with rotation on disk (set per service in the compose file).

## 8b. AMQP consumers: a queue with no consumer

Every consumer in application-, infrastructure- and payment-service runs in its worker container
under a supervisor: a broker drop, a RabbitMQ restart, an auth failure or a crash reconnects with
jittered exponential backoff (1 s to 60 s), and the heartbeat is `AMQP_HEARTBEAT_SECONDS`
(default 60). Before this, the `infrastructure-service.application-events` consumer died on the
first broker error and stayed dead until a container restart: its Application mirror went stale
and deleting an infrastructure answered 409 "applications still exist" forever.

**What tells you.**
- `doctor.sh` lists every RabbitMQ queue (`rabbitmqctl list_queues name consumers
  messages_ready`). It warns when a queue has no consumer, and when a queue with a consumer has
  held ready messages for `DOCTOR_QUEUE_READY_MINUTES` (5). It skips `*.dlq` queues and, unless
  the legacy-dns profile runs, the dns-writer queue. It keeps backlog timestamps in
  `DOCTOR_STATE_DIR` (`/var/lib/launchpad-doctor`).
- `/api/v1/metrics/` shows `launchpad_amqp_consumer_connected{queue}`,
  `..._report_age_seconds`, `..._reconnects` and `..._last_delivery_age_seconds` (`-1` = never;
  an idle queue is not a fault). The workers write them to Redis every 30 s
  (`amqp:consumer-liveness:<service>`, 10-minute TTL). `doctor.sh` warns on a disconnected
  consumer and on a report older than `DOCTOR_CONSUMER_REPORT_MAX` (180 s), which means the
  worker itself is gone or wedged.
- By hand: `docker compose exec rabbitmq rabbitmqctl list_queues name consumers messages_ready`.

**What to do.**
1. Look at the owning worker's log (`docker compose logs --since 30m infrastructure-worker`) for
   `AMQP Consumer [...] reconnecting` or `crashed; restarting it`. A consumer that keeps
   reconnecting usually means RabbitMQ credentials or permissions (rerun
   `init/rabbitmq-init.sh` through `deploy.sh`) or a broker that is down.
2. If the worker is stopped or wedged: `docker compose restart <service>-worker`. Messages wait in
   the durable queue and are consumed when it is back.
3. Infrastructure delete no longer depends on the mirror being current: it checks
   application-service first, and the worker repairs every mirror every
   `INFRA_APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS` (900).
   `docker compose exec infrastructure-service python manage.py reconcile_application_mirror`
   repairs it now.

**Drill (test host).** `rabbitmqctl close_all_connections drill`, then `docker compose restart
rabbitmq`: every queue is back at one consumer within about 15 s, and `doctor.sh` is clean.
Stop a worker: `doctor.sh` warns at once (no consumer) and after 3 minutes (stale report).

