#!/usr/bin/env bash
# set-demo-mode.sh flips a production-guarded host to the demo profile and set-real-mode.sh flips
# it back; check-env.sh refuses unknown DEPLOY_ENV values and half-mocked demo hosts.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0
ok() { echo "ok - $*"; }
no() { echo "not ok - $*"; fails=$((fails + 1)); }

host="$work/host"
fresh() { # a host that already went through set-real-mode.sh (production guard, no platform AWS)
    rm -rf "$host" "$work/backups"
    mkdir -p "$host" "$work/backups"
    cp "$here/check-env.sh" "$here/set-real-mode.sh" "$here/set-demo-mode.sh" "$host/"
    python3 "$here/gen-env.py" --dummy --out "$host/env" >/dev/null
    cp "$here"/env/*.env.example "$host/env/"
    BACKUP_ROOT="$work/backups" "$host/set-real-mode.sh" "$host" >/dev/null 2>&1
}
check() { env -u DEPLOY_ENV -u LAUNCHPAD_TEST_HOST "$@" "$host/check-env.sh" "$host/env" >"$work/out" 2>&1; }
key() { grep -E "^$2=" "$host/$1" | tail -1 | cut -d= -f2-; }
setkey() { sed -i "s|^$2=.*|$2=$3|" "$host/$1"; grep -qE "^$2=" "$host/$1" || echo "$2=$3" >> "$host/$1"; }
non_mode_lines() { cat "$host"/env/*.env | grep -vE '^MODE=' | sha256sum; }

fresh
[ "$(key .env DEPLOY_ENV)" = production ] && ok "starts on the production guard" || no "fixture is not production"
before_env="$(sha256sum "$host/.env" "$host"/env/*.env)"
if env -u LAUNCHPAD_TEST_HOST BACKUP_ROOT="$work/backups" "$host/set-demo-mode.sh" "$host" >"$work/flip" 2>&1; then
    no "set-demo-mode.sh ran without LAUNCHPAD_TEST_HOST=1"
else
    ok "set-demo-mode.sh refuses without LAUNCHPAD_TEST_HOST=1"
fi
[ "$before_env" = "$(sha256sum "$host/.env" "$host"/env/*.env)" ] && ok "refusal changed nothing" || no "refusal changed files"

kept="$(non_mode_lines)"
backups_before="$(ls -d "$work/backups"/launchpad-env-backup-* | sort)"
LAUNCHPAD_TEST_HOST=1 BACKUP_ROOT="$work/backups" "$host/set-demo-mode.sh" "$host" >"$work/flip" 2>&1 \
    && ok "set-demo-mode.sh flips the host" || { no "set-demo-mode.sh failed"; cat "$work/flip"; }
[ "$(key .env DEPLOY_ENV)" = demo ] && ok ".env DEPLOY_ENV=demo" || no ".env DEPLOY_ENV not demo"
for f in application.env infrastructure.env dns-writer.env payment.env; do
    [ "$(key "env/$f" MODE)" = dev ] && ok "$f MODE=dev" || no "$f MODE not dev"
done
[ "$kept" = "$(non_mode_lines)" ] && ok "only MODE lines changed (platform values, ALLOW_NO_PLATFORM_AWS kept)" \
    || no "set-demo-mode.sh changed more than MODE"
bad_modes="$(find "$host/env" -name '*.env' ! -perm 600)"
[ -z "$bad_modes" ] && ok "every env file stays mode 600" || no "not 600: $bad_modes"
this_backup="$(comm -13 <(echo "$backups_before") <(ls -d "$work/backups"/launchpad-env-backup-* | sort))"
[ "$(echo "$this_backup" | grep -c .)" = 1 ] && ok "the flip wrote exactly one new backup" || no "expected one new backup, got: $this_backup"
grep -q "^MODE=prod" "$this_backup/env/application.env" \
    && ok "backup holds the production env" || no "backup is not the production env"
grep -qE "test-|CHANGE_ME|arn:aws" "$work/flip" && no "set-demo-mode.sh printed a value" || ok "set-demo-mode.sh prints no values"
check LAUNCHPAD_TEST_HOST=1 && ok "demo host passes check-env.sh as a test host" || { no "demo host fails check-env.sh"; cat "$work/out"; }
check && no "demo host passed check-env.sh without LAUNCHPAD_TEST_HOST" || ok "demo host refused without LAUNCHPAD_TEST_HOST"

BACKUP_ROOT="$work/backups" "$host/set-real-mode.sh" "$host" >"$work/back" 2>&1 \
    && ok "set-real-mode.sh flips the demo host back" || { no "set-real-mode.sh failed"; cat "$work/back"; }
[ "$(key .env DEPLOY_ENV)" = production ] && [ "$(key env/infrastructure.env MODE)" = prod ] \
    && ok "back on DEPLOY_ENV=production, MODE=prod" || no "not back on production"
check && ok "round-tripped host passes check-env.sh without LAUNCHPAD_TEST_HOST" || { no "round trip fails check-env.sh"; cat "$work/out"; }

fresh
LAUNCHPAD_TEST_HOST=1 BACKUP_ROOT="$work/backups" "$host/set-demo-mode.sh" "$host" >/dev/null 2>&1
setkey .env DEPLOY_ENV prod
check LAUNCHPAD_TEST_HOST=1 && no "DEPLOY_ENV=prod (a typo) passed" || ok "unknown DEPLOY_ENV refused"
grep -q "DEPLOY_ENV must be production or demo" "$work/out" && ok "refusal names the allowed values" || no "refusal unclear"
setkey .env DEPLOY_ENV demo
setkey env/application.env MODE prod
check LAUNCHPAD_TEST_HOST=1 && no "half-mocked demo (application prod, infrastructure dev) passed" || ok "mixed MODE refused in demo"
setkey env/infrastructure.env MODE prod
check LAUNCHPAD_TEST_HOST=1 && ok "demo with MODE=prod in both (Floci lane) passes" || { no "Floci-style demo refused"; cat "$work/out"; }

fresh
setkey env/gateway.env DEBUG True
before="$(sha256sum "$host/.env" "$host"/env/*.env)"
if LAUNCHPAD_TEST_HOST=1 BACKUP_ROOT="$work/backups" "$host/set-demo-mode.sh" "$host" >"$work/flip" 2>&1; then
    no "set-demo-mode.sh succeeded although check-env.sh fails"
else
    ok "set-demo-mode.sh fails when check-env.sh fails"
fi
[ "$before" = "$(sha256sum "$host/.env" "$host"/env/*.env)" ] && ok "a failed flip restores the previous env" \
    || no "a failed flip left the env changed"

[ "$fails" = 0 ] && echo "All assertions passed." || { echo "$fails assertion(s) failed" >&2; exit 1; }
