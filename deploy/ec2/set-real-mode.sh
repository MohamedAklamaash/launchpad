#!/usr/bin/env bash
# Flips an existing host from demo mode (MODE=dev, mocked AWS) to the production guard:
#   .env                          DEPLOY_ENV=production
#   application/infrastructure/dns-writer/payment.env   MODE=prod
#   any of those with placeholder platform AWS values    ALLOW_NO_PLATFORM_AWS=1
# Backs up .env and env/ first (root-only), keeps every file mode 600, then runs check-env.sh and
# restores the backup if it fails. Prints no values. Redeploy afterwards: ./deploy.sh <sha>.
#   usage: set-real-mode.sh [launchpad dir]   (default: the directory holding this script)
#   BACKUP_ROOT (default /root) is where launchpad-env-backup-<timestamp>/ is written.
set -euo pipefail
root="$(cd "${1:-$(dirname "$0")}" && pwd)"
env_dir="$root/env"
backup_root="${BACKUP_ROOT:-/root}"

[ -f "$root/.env" ] && [ -d "$env_dir" ] || { echo "no .env and env/ under $root" >&2; exit 2; }
for f in application.env infrastructure.env; do
    [ -f "$env_dir/$f" ] || { echo "$env_dir/$f missing" >&2; exit 2; }
    if grep -qE '^AWS_ENDPOINT_URL=.+' "$env_dir/$f"; then
        echo "$f points at an AWS emulator (AWS_ENDPOINT_URL); remove it by hand first" >&2
        exit 2
    fi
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

set_key() { # file key value
    if grep -qE "^$2=" "$1"; then
        sed -i "s|^$2=.*|$2=$3|" "$1"
    else
        printf '%s=%s\n' "$2" "$3" >> "$1"
    fi
    chmod 600 "$1"
}

has_placeholder() { # file keys...
    local file="$1" k v; shift
    for k in "$@"; do
        v="$(grep -E "^$k=" "$file" | head -1 | cut -d= -f2-)"
        v="${v,,}"
        if [ -z "$v" ] || [[ "$v" == *change_me* || "$v" == test-* || "$v" == *123456789012* || "$v" == *000000000000* ]] \
            || [[ "$v" =~ ^(test|dev|mock|none|placeholder|changeme)$ ]]; then
            return 0
        fi
    done
    return 1
}

set_key "$root/.env" DEPLOY_ENV production
for f in application.env infrastructure.env dns-writer.env payment.env; do
    [ -f "$env_dir/$f" ] && set_key "$env_dir/$f" MODE prod
done
# The default path (keyless trust, in-account builds, customer-account URLs) needs no platform AWS
# value. ALLOW_NO_PLATFORM_AWS=1 is added only to a legacy path whose values are still placeholders.
keyval() { grep -E "^$2=" "$1" 2>/dev/null | head -1 | cut -d= -f2-; }
infra_env="$env_dir/infrastructure.env"
keyless=0
if [ -n "$(keyval "$infra_env" LAUNCHPAD_OIDC_ISSUER)" ] && [ -n "$(keyval "$infra_env" LAUNCHPAD_OIDC_SIGNING_KEYS)" ] \
    && [ "$(keyval "$infra_env" AWS_DEFAULT_TRUST_MODE)" != external_id ]; then
    keyless=1
fi
app_platform_vars=()
[ "$keyless" = 1 ] && [ -n "$(keyval "$env_dir/application.env" SESSION_BROKER_TOKEN)" ] \
    || app_platform_vars+=(AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY)
if grep -Eq '^LEGACY_PLATFORM_BUILDER_ENABLED=(1|true|yes)$' "$env_dir/application.env" 2>/dev/null; then
    app_platform_vars+=(PLATFORM_BUILDER_SOURCE_BUCKET PLATFORM_BUILDER_LAUNCHER_ROLE_ARN PLATFORM_BUILDER_CLUSTER
        PLATFORM_BUILDER_TASK_DEFINITION PLATFORM_BUILDER_SUBNET_IDS PLATFORM_BUILDER_SECURITY_GROUP_ID
        PLATFORM_BUILDER_LOG_GROUP)
fi
[ "${#app_platform_vars[@]}" -gt 0 ] && has_placeholder "$env_dir/application.env" "${app_platform_vars[@]}" \
    && set_key "$env_dir/application.env" ALLOW_NO_PLATFORM_AWS 1
[ "$keyless" != 1 ] && has_placeholder "$infra_env" AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY LAUNCHPAD_PLATFORM_PRINCIPAL_ARN \
    && set_key "$infra_env" ALLOW_NO_PLATFORM_AWS 1
grep -Eq '^LEGACY_PLATFORM_DNS_ENABLED=true$' "$infra_env" 2>/dev/null && [ -f "$env_dir/dns-writer.env" ] \
    && has_placeholder "$env_dir/dns-writer.env" PLATFORM_DNS_ZONE_ID PLATFORM_DNS_ACCOUNT_ID PLATFORM_DNS_ACCESS_KEY_ID \
    PLATFORM_DNS_SECRET_ACCESS_KEY \
    && set_key "$env_dir/dns-writer.env" ALLOW_NO_PLATFORM_AWS 1

if ! env -u LAUNCHPAD_TEST_HOST -u DEPLOY_ENV "$root/check-env.sh" "$env_dir"; then
    restore
    echo "check-env.sh failed; nothing changed. Fix the reported values and run again." >&2
    exit 1
fi
echo "real mode set. Redeploy to apply it: cd $root && ./deploy.sh <release sha>"
