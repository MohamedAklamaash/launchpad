#!/usr/bin/env bash
set -euo pipefail
root="$(cd "${1:-$(dirname "$0")}" && pwd)"
env_dir="$root/env"
backup_root="${BACKUP_ROOT:-/root}"

if [ "${LAUNCHPAD_TEST_HOST:-0}" != 1 ]; then
    echo "demo mode mocks every cloud call; run with LAUNCHPAD_TEST_HOST=1 to confirm this host may run it" >&2
    exit 2
fi
[ -f "$root/.env" ] && [ -d "$env_dir" ] || { echo "no .env and env/ under $root" >&2; exit 2; }
for f in application.env infrastructure.env; do
    [ -f "$env_dir/$f" ] || { echo "$env_dir/$f missing" >&2; exit 2; }
done

umask 077
mkdir -p "$backup_root"
backup="$(mktemp -d "$backup_root/launchpad-env-backup-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
cp -p "$root/.env" "$backup/.env"
cp -Rp "$env_dir" "$backup/env"
echo "backed up .env and env/ to $backup"

restore() {
    cp -p "$backup/.env" "$root/.env"
    cp -p "$backup/env/"*.env "$env_dir/"
    echo "restored the previous env from $backup" >&2
}

set_key() {
    if grep -qE "^$2=" "$1"; then
        sed -i "s|^$2=.*|$2=$3|" "$1"
    else
        printf '%s=%s\n' "$2" "$3" >> "$1"
    fi
    chmod 600 "$1"
}

set_key "$root/.env" DEPLOY_ENV demo
for f in application.env infrastructure.env dns-writer.env payment.env; do
    [ -f "$env_dir/$f" ] && set_key "$env_dir/$f" MODE dev
done

if ! env -u DEPLOY_ENV LAUNCHPAD_TEST_HOST=1 "$root/check-env.sh" "$env_dir"; then
    restore
    echo "check-env.sh failed; nothing changed. Fix the reported values and run again." >&2
    exit 1
fi
echo "demo mode set. Redeploy to apply it: cd $root && LAUNCHPAD_TEST_HOST=1 ./deploy.sh <release sha>"
echo "then seed the demo organization: cd $root && demo/seed-demo.sh"
