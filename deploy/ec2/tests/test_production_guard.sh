#!/usr/bin/env bash
# check-env.sh refuses mock AWS on the production stack, and set-real-mode.sh flips a demo host
# to the production guard safely. Runs against gen-env.py --dummy output in a temp dir.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0
ok() { echo "ok - $*"; }
no() { echo "not ok - $*"; fails=$((fails + 1)); }

fresh() {
    rm -rf "$work/host" "$work/backups"
    mkdir -p "$work/host" "$work/backups"
    cp "$here/check-env.sh" "$here/set-real-mode.sh" "$work/host/"
    python3 "$here/gen-env.py" --dummy "$@" --out "$work/host/env" >/dev/null
    cp "$here"/env/*.env.example "$work/host/env/"
}
check() { env -u DEPLOY_ENV -u LAUNCHPAD_TEST_HOST "$@" "$work/host/check-env.sh" "$work/host/env" >"$work/out" 2>&1; }
setkey() { sed -i "s|^$2=.*|$2=$3|" "$work/host/$1"; grep -qE "^$2=" "$work/host/$1" || echo "$2=$3" >> "$work/host/$1"; }
key() { grep -E "^$2=" "$work/host/$1" | tail -1 | cut -d= -f2-; }

fresh
if check; then no "a demo env (DEPLOY_ENV=demo) passed without LAUNCHPAD_TEST_HOST=1"; else ok "demo env refused without LAUNCHPAD_TEST_HOST=1"; fi
grep -q "DEPLOY_ENV=demo is for disposable test hosts" "$work/out" && ok "refusal names DEPLOY_ENV" || no "refusal does not name DEPLOY_ENV"
if check LAUNCHPAD_TEST_HOST=1; then ok "demo env passes on a declared test host"; else no "demo env refused on a test host"; cat "$work/out"; fi

setkey .env DEPLOY_ENV production
if check LAUNCHPAD_TEST_HOST=1; then no "MODE=dev passed with DEPLOY_ENV=production"; else ok "MODE=dev refused in production even on a test host"; fi
grep -q "MODE must be prod" "$work/out" && ok "refusal names MODE" || no "refusal does not name MODE"

sed -i '/^DEPLOY_ENV=/d' "$work/host/.env"
if check LAUNCHPAD_TEST_HOST=1; then no "missing DEPLOY_ENV did not default to production"; else ok "missing DEPLOY_ENV defaults to production"; fi

fresh
for f in application.env infrastructure.env; do setkey "env/$f" MODE prod; done
setkey .env DEPLOY_ENV production
setkey env/infrastructure.env AWS_DEFAULT_TRUST_MODE external_id
if check; then no "placeholder platform values passed in production"; else ok "placeholder platform values refused in production"; fi
grep -q "infrastructure.env has placeholder platform AWS values: AWS_ACCESS_KEY_ID" "$work/out" \
    && ok "refusal lists the placeholder keys" || { no "refusal does not list the keys"; cat "$work/out"; }
grep -q "test-aws" "$work/out" && no "refusal printed a value" || ok "refusal prints no values"

# Keyless trust (the default once LAUNCHPAD_OIDC_* is set): infrastructure.env needs no platform AWS identity.
sed -i '/^AWS_DEFAULT_TRUST_MODE=/d' "$work/host/env/infrastructure.env"
check || true
grep -q "infrastructure.env" "$work/out" \
    && { no "keyless infrastructure.env still needs platform AWS values"; grep infrastructure.env "$work/out"; } \
    || ok "keyless infrastructure.env needs no platform AWS values"
grep -q "application.env has placeholder platform AWS values" "$work/out" \
    && { no "keyless application.env still needs platform AWS values"; grep application.env "$work/out"; } \
    || ok "keyless application.env (broker token set, legacy builder off) needs no platform AWS values"
setkey env/infrastructure.env AWS_DEFAULT_TRUST_MODE bogus
check || true; grep -q "AWS_DEFAULT_TRUST_MODE must be" "$work/out" && ok "bad AWS_DEFAULT_TRUST_MODE refused" || no "bad trust mode passed"
setkey env/infrastructure.env AWS_DEFAULT_TRUST_MODE web_identity
setkey env/infrastructure.env LAUNCHPAD_OIDC_ISSUER http://launchpad.example
check || true; grep -q "LAUNCHPAD_OIDC_ISSUER must be" "$work/out" && ok "non-https issuer refused" || no "http issuer passed"
setkey env/infrastructure.env LAUNCHPAD_OIDC_ISSUER https://launchpad.example
setkey env/infrastructure.env LAUNCHPAD_OIDC_SIGNING_KEYS "-----BEGIN PRIVATE KEY-----"
check || true; grep -q "never an inline PEM" "$work/out" && ok "inline signing key refused" || no "inline PEM passed"
grep -q "BEGIN PRIVATE" "$work/out" && no "refusal printed the key" || ok "refusal prints no key"

fresh
BACKUP_ROOT="$work/backups" "$work/host/set-real-mode.sh" "$work/host" >"$work/flip" 2>&1 \
    && ok "set-real-mode.sh flips a dummy demo host" || { no "set-real-mode.sh failed"; cat "$work/flip"; }
[ "$(key .env DEPLOY_ENV)" = production ] && ok ".env DEPLOY_ENV=production" || no ".env DEPLOY_ENV not production"
# The default path (keyless trust, in-account builds, customer-account URLs) needs no platform
# AWS value, so the flip adds no ALLOW_NO_PLATFORM_AWS and leaves no platform key anywhere.
for f in application.env infrastructure.env; do
    [ "$(key "env/$f" MODE)" = prod ] && [ -z "$(key "env/$f" ALLOW_NO_PLATFORM_AWS)" ] \
        && ok "$f MODE=prod without ALLOW_NO_PLATFORM_AWS" || no "$f not flipped cleanly"
done
[ ! -e "$work/host/env/dns-writer.env" ] && ok "no dns-writer.env by default" || no "gen-env wrote dns-writer.env"
grep -lE '^(AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|LAUNCHPAD_PLATFORM_PRINCIPAL_ARN|PLATFORM_BUILDER_[A-Z_]+|PLATFORM_DNS_[A-Z_]+)=' \
    "$work/host/env/"*.env >/dev/null 2>&1 && no "a platform AWS value is set by default" || ok "no platform AWS value is set by default"
bad_modes="$(find "$work/host/env" -name '*.env' ! -perm 600)"
[ -z "$bad_modes" ] && ok "every env file stays mode 600" || no "not 600: $bad_modes"
ls "$work/backups"/launchpad-env-backup-*/env/application.env >/dev/null 2>&1 \
    && ok "backup written" || no "no backup"
grep -q "MODE=dev" "$work/backups"/launchpad-env-backup-*/env/application.env \
    && ok "backup holds the old MODE=dev" || no "backup is not the old env"
grep -qE "test-|CHANGE_ME" "$work/flip" && no "set-real-mode printed a value" || ok "set-real-mode prints no values"
check && ok "flipped env passes check-env.sh" || { no "flipped env fails check-env.sh"; cat "$work/out"; }

# Under external-id trust (the rollback), application-service needs the platform keys again.
setkey env/infrastructure.env AWS_DEFAULT_TRUST_MODE external_id
setkey env/application.env ALLOW_NO_PLATFORM_AWS 0
check && no "placeholders passed after ALLOW_NO_PLATFORM_AWS was turned off" || ok "ALLOW_NO_PLATFORM_AWS=0 restores the hard error"
setkey env/application.env ALLOW_NO_PLATFORM_AWS 1
sed -i '/^AWS_DEFAULT_TRUST_MODE=/d' "$work/host/env/infrastructure.env"

setkey env/application.env AWS_ENDPOINT_URL http://floci:4566
check && no "AWS_ENDPOINT_URL passed in production" || ok "AWS_ENDPOINT_URL refused in production"
sed -i '/^AWS_ENDPOINT_URL=/d' "$work/host/env/application.env"

setkey env/infrastructure.env CLOUD_API_ENDPOINT_URL_GCP http://127.0.0.1:8601
check && no "CLOUD_API_ENDPOINT_URL_GCP passed in production" || ok "CLOUD_API_ENDPOINT_URL_GCP refused in production"
sed -i '/^CLOUD_API_ENDPOINT_URL_GCP=/d' "$work/host/env/infrastructure.env"

setkey env/infrastructure.env AWS_ACCESS_KEY_ID AKIAREALPLATFORMKEY1
setkey env/infrastructure.env AWS_SECRET_ACCESS_KEY real-looking-secret-value
setkey env/infrastructure.env LAUNCHPAD_PLATFORM_PRINCIPAL_ARN arn:aws:iam::403260035234:user/launchpad-platform
sed -i '/^ALLOW_NO_PLATFORM_AWS=/d' "$work/host/env/infrastructure.env"
check && ok "real platform values pass without ALLOW_NO_PLATFORM_AWS" || { no "real values refused"; cat "$work/out"; }

# Builds run in the customer's account: application.env needs no PLATFORM_BUILDER_* values
# unless the legacy platform builder is switched on.
setkey env/application.env AWS_ACCESS_KEY_ID AKIAREALPLATFORMKEY1
setkey env/application.env AWS_SECRET_ACCESS_KEY real-looking-secret-value
setkey env/application.env PLATFORM_BUILDER_CLUSTER CHANGE_ME
sed -i '/^ALLOW_NO_PLATFORM_AWS=/d' "$work/host/env/application.env"
check && ok "placeholder PLATFORM_BUILDER_* pass while the legacy builder is off" \
    || { no "builder placeholders refused with the legacy builder off"; cat "$work/out"; }
setkey env/application.env LEGACY_PLATFORM_BUILDER_ENABLED true
check && no "placeholder PLATFORM_BUILDER_* passed with the legacy builder on" \
    || { grep -q PLATFORM_BUILDER_CLUSTER "$work/out" && ok "legacy builder on requires its PLATFORM_BUILDER_* values" \
        || { no "refusal does not name the builder key"; cat "$work/out"; }; }

fresh
setkey env/gateway.env DEBUG True
before="$(sha256sum "$work/host/env/application.env" "$work/host/.env")"
if BACKUP_ROOT="$work/backups" "$work/host/set-real-mode.sh" "$work/host" >"$work/flip" 2>&1; then
    no "set-real-mode.sh succeeded although check-env.sh fails"
else
    ok "set-real-mode.sh fails when check-env.sh fails"
fi
[ "$(sha256sum "$work/host/env/application.env" "$work/host/.env")" = "$before" ] \
    && ok "a failed flip restores the previous env" || no "a failed flip left the env changed"

# The platform DNS zone is legacy: a production host needs no dns-writer.env and no
# PLATFORM_DNS_* / PLATFORM_BASE_DOMAIN unless it turns LEGACY_PLATFORM_DNS_ENABLED on.
fresh --legacy-dns
BACKUP_ROOT="$work/backups" "$work/host/set-real-mode.sh" "$work/host" >"$work/flip" 2>&1 || { no "flip failed"; cat "$work/flip"; }
rm -f "$work/host/env/dns-writer.env"
sed -i '/^PLATFORM_BASE_DOMAIN=/d' "$work/host/env/application.env" "$work/host/env/infrastructure.env"
check && ok "production passes with no dns-writer.env and no PLATFORM_BASE_DOMAIN" || { no "legacy DNS still required"; cat "$work/out"; }
setkey env/infrastructure.env LEGACY_PLATFORM_DNS_ENABLED true
check && no "legacy DNS on passed without dns-writer.env" || ok "legacy DNS on requires dns-writer.env"
fresh --legacy-dns
BACKUP_ROOT="$work/backups" "$work/host/set-real-mode.sh" "$work/host" >"$work/flip" 2>&1 || { no "flip failed"; cat "$work/flip"; }
for f in application.env infrastructure.env dns-writer.env; do
    setkey "env/$f" LEGACY_PLATFORM_DNS_ENABLED true
    setkey "env/$f" PLATFORM_BASE_DOMAIN apps.example.com
done
sed -i '/^ALLOW_NO_PLATFORM_AWS=/d' "$work/host/env/dns-writer.env"
check && no "legacy DNS with placeholder PLATFORM_DNS_* passed" || ok "legacy DNS refuses placeholder PLATFORM_DNS_*"
grep -q "dns-writer.env has placeholder platform AWS values: PLATFORM_DNS_ZONE_ID" "$work/out" \
    && ok "refusal names PLATFORM_DNS_ZONE_ID" || { no "refusal does not name the DNS keys"; cat "$work/out"; }
setkey env/dns-writer.env ALLOW_NO_PLATFORM_AWS 1
check && ok "legacy DNS with ALLOW_NO_PLATFORM_AWS=1 passes" || { no "legacy DNS opt-out refused"; cat "$work/out"; }
setkey env/infrastructure.env PLATFORM_BASE_DOMAIN other.example.com
check && no "differing PLATFORM_BASE_DOMAIN passed" || ok "legacy DNS needs one PLATFORM_BASE_DOMAIN"

[ "$fails" = 0 ] && echo "All assertions passed." || { echo "$fails assertion(s) failed"; exit 1; }
