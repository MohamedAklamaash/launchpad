# Release candidate: go / no-go

Use this to decide whether a release candidate (RC) is promoted to the production host, and
whether the host leaves demo mode at the same time. Every **No-go** item stops the promotion.
The mechanics are in `deploy/ec2/RUNBOOK.md` §6c (`promote.sh`).

Fill in before starting:
- **RC sha:**
- **Previous sha:** the rollback target; `TAG=` in `/opt/launchpad/.env`.
- **Mode move:** demo → production, or production → production.
- **Decided by:**
- **Date:**

## 1. The release candidate

| Check | How | No-go if |
|---|---|---|
| One sha for every image | `Publish Docker Images` run with `workflow_dispatch services=all` for the RC sha | any of the 10 `launchpad-*` images is missing that tag (a push-triggered publish only rebuilds changed services) |
| CI green on the RC commit | Actions → CI on the RC sha | any required job red. GitGuardian findings on test fixtures are the owner's documented exception |
| Kind lane green | the `Kubernetes lane (kind)` job | red (bring-your-own Kubernetes is Preview, but its deploy path is shared) |
| Frontend built for production | the publish run's `PUBLIC_GATEWAY_URL` repo variable | unset or pointing anywhere but the production origin (`NEXT_PUBLIC_*` is baked in at build time) |
| Script ref | `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` on the frontend build | a `policy.json` version bump since the last release without a matching script-ref bump (CLAUDE.md) |
| Migrations backward-compatible | review every new migration since the previous sha | a migration the previous release cannot run on (dropped or renamed column, NOT NULL without a default). That breaks the rollback |
| Rehearsed | `promote.sh <rc> --mode production --purge-demo` on a throwaway stack, then `promote.sh <previous>` | it was not rehearsed at this sha, or either step failed |

## 2. The host, before the promotion

| Check | How | No-go if |
|---|---|---|
| Backups work | newest `/var/backups/launchpad/*-nightly`, and a restore drill this month (RUNBOOK §6b) | no backup in the last 26 h, or no successful drill |
| Age key available | the owner can open the password manager entry for `BACKUP_AGE_RECIPIENT`'s private key | not available: a purge or a bad migration could not be undone |
| Disk | `df -h /` and Docker root | under 5 GB free (two full image sets plus a dump) |
| Env complete for production | `sudo ./check-env.sh ./env` with `DEPLOY_ENV=production` semantics (`set-real-mode.sh` runs it) | any FAIL. The default path (keyless trust, in-account builds, customer-account URLs) needs no platform AWS value and no `ALLOW_NO_PLATFORM_AWS`; that flag is a GO only for a legacy path (external_id, platform builder, platform DNS) whose actions you accept are refused until its values are real |
| Credential key | `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS` in `infrastructure.env` | missing while `REAL_PROVISIONING_PROVIDERS` lists a provider |
| Test-only switches absent | `grep -E 'LAUNCHPAD_TEST_HOST\|LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS\|AWS_ENDPOINT_URL' /opt/launchpad/.env /opt/launchpad/env/*.env` | any match |
| Caddyfile reviewed | `git diff <previous> <rc> -- deploy/ec2/Caddyfile*` | a change nobody has read (`promote.sh` recreates caddy for it, which is a brief edge restart) |
| Doctor baseline | `sudo ./doctor.sh` | any WARN you cannot explain. Expected on a new host: no backup timer yet |

## 3. Demo data (demo → production only)

| Check | How | No-go if |
|---|---|---|
| Demo is over | owner confirmation | anyone still needs the demo stack |
| Purge chosen | `--purge-demo` on the command line | not chosen. `promote.sh` refuses the move without it, and `--keep-demo` is refused while demo rows exist |
| Gate passes | `promote.sh` prints `ok    no demo infrastructures left` before the flip | it refuses. Delete the listed demo infrastructures in the dashboard, or restore, and start again |
| Residue decided | the demo owner `maya@acme-robotics.example` and the orgs `Acme Robotics` and `maya-acme` stay in `auth_db` after a purge | nobody decided whether they stay (harmless, but visible in member lists) or are removed by hand |

## 4. During and after

| Check | How | No-go (roll back) if |
|---|---|---|
| Promotion finished | `promoted: <rc> in production mode` and the timing summary | `ROLLED BACK` or `ROLLBACK ... ALSO FAILED`. For the latter, follow the printed RUNBOOK §6b pointer |
| Smoke | inside `deploy.sh` and after a caddy recreate | any FAIL (`promote.sh` rolls back by itself) |
| Manual checks | RUNBOOK §5: GitHub login, an org invite email, a log stream | a login or invite failure |
| Rollback still possible | `TAG` of the previous release recorded above | not recorded |

Rollback at any point: `sudo ./promote.sh <previous sha> --mode production`. In the rehearsal it
took 56 s; smoke covers it. Purged demo data comes back only by restoring the `*-prepromote` dump.

When the promotion is kept, delete the clear-text env snapshots: `/root/launchpad-promote-*` and
`/root/launchpad-env-backup-*`.
