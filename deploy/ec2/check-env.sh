#!/usr/bin/env bash
# Verifies /opt/launchpad/env/*.env against the committed *.env.example templates:
#   1. every key in the template exists in the real file with a non-placeholder value
#   2. values that must match across services are byte-identical
#   3. dns-writer.env / the other files respect the isolation rules
# Usage: check-env.sh [env-dir]   (default: ./env next to this script)
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dir="${1:-$here/env}"
fail=0
bad() { echo "FAIL: $*" >&2; fail=1; }

val() { grep -E "^$2=" "$1" 2>/dev/null | head -1 | cut -d= -f2-; }

# The platform DNS zone is legacy: dns-writer.env and PLATFORM_DNS_* / PLATFORM_BASE_DOMAIN are
# checked only when infrastructure.env turns it on (LEGACY_PLATFORM_DNS_ENABLED=true).
legacy_dns=0
[[ "$(val "$dir/infrastructure.env" LEGACY_PLATFORM_DNS_ENABLED | tr '[:upper:]' '[:lower:]')" = true ]] && legacy_dns=1

# Edge mode decides whether cloudflared.env is required (see lib.sh).
edge="${EDGE_MODE:-$(grep -E '^EDGE_MODE=' "$dir/../.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)}"
edge="${edge:-direct}"

# Keyless trust (Launchpad's OIDC issuer, docs/KEYLESS_TRUST.md): infrastructure-service then needs
# no platform AWS identity, so these may stay placeholders. AWS_DEFAULT_TRUST_MODE=external_id undoes it.
keyless=0
if [ -n "$(val "$dir/infrastructure.env" LAUNCHPAD_OIDC_ISSUER)" ] \
    && [ -n "$(val "$dir/infrastructure.env" LAUNCHPAD_OIDC_SIGNING_KEYS)" ] \
    && [ "$(val "$dir/infrastructure.env" AWS_DEFAULT_TRUST_MODE)" != external_id ]; then
    keyless=1
fi
KEYLESS_OPTIONAL="AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY LAUNCHPAD_PLATFORM_PRINCIPAL_ARN"
# application-service reaches keyless infrastructures through infrastructure-service's session
# broker, so its platform keys are optional too once SESSION_BROKER_TOKEN is set there.
APP_KEYLESS_OPTIONAL="AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY"
app_broker="$(val "$dir/application.env" SESSION_BROKER_TOKEN)"
keyless_optional() {
    [ "$keyless" = 1 ] || return 1
    case "$1" in
        infrastructure.env) [[ " $KEYLESS_OPTIONAL " == *" $2 "* ]] ;;
        application.env) [ -n "$app_broker" ] && [[ "$app_broker" != *CHANGE_ME* ]] && [[ " $APP_KEYLESS_OPTIONAL " == *" $2 "* ]] ;;
        *) return 1 ;;
    esac
}

for tpl in "$here"/env/*.env.example; do
    name="$(basename "$tpl" .example)"
    [ "$name" = cloudflared.env ] && [ "$edge" != tunnel ] && continue
    [ "$name" = dns-writer.env ] && [ "$legacy_dns" != 1 ] && continue
    real="$dir/$name"
    [ -f "$real" ] || { bad "$name missing"; continue; }
    while IFS= read -r line; do
        case "$line" in ''|\#*) continue ;; esac
        key="${line%%=*}"
        keyless_optional "$name" "$key" && continue
        v="$(val "$real" "$key")"
        [ -n "$v" ] || bad "$name: $key missing or empty"
        case "$v" in *CHANGE_ME*) bad "$name: $key still a placeholder" ;; esac
    done < "$tpl"
done

same() {
    local key="$1"; shift
    local first="" f v
    for f in "$@"; do
        v="$(val "$dir/$f" "$key")"
        [ -n "$first" ] || first="$v"
        [ "$v" = "$first" ] || bad "$key differs between $* (compare $f)"
    done
}
same JWT_SECRET auth.env user.env notification.env application.env infrastructure.env payment.env
same INTERNAL_API_TOKEN gateway.env auth.env user.env notification.env application.env infrastructure.env payment.env
if [ "$legacy_dns" = 1 ]; then
    same LEGACY_PLATFORM_DNS_ENABLED application.env infrastructure.env dns-writer.env
    same PLATFORM_BASE_DOMAIN application.env infrastructure.env dns-writer.env
    [ -n "$(val "$dir/infrastructure.env" PLATFORM_BASE_DOMAIN)" ] \
        || bad "LEGACY_PLATFORM_DNS_ENABLED=true needs PLATFORM_BASE_DOMAIN in application.env, infrastructure.env and dns-writer.env"
fi
same EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS auth.env infrastructure.env
same GITHUB_TOKEN_ENCRYPTION_KEYS auth.env application.env
same METRICS_TOKEN application.env infrastructure.env
same SESSION_BROKER_TOKEN application.env infrastructure.env
for f in gateway.env auth.env user.env notification.env payment.env dns-writer.env; do
    grep -qE '^SESSION_BROKER_TOKEN=' "$dir/$f" 2>/dev/null && bad "$f must not hold SESSION_BROKER_TOKEN (only application and infrastructure do)"
done

# GitHub token seal: comma list, each entry standard base64 of exactly 32 bytes. Checked
# without printing the value.
val "$dir/auth.env" GITHUB_TOKEN_ENCRYPTION_KEYS | python3 -c '
import base64, binascii, sys
raw = sys.stdin.read().strip()
try:
    ok = bool(raw) and all(len(base64.b64decode(k.strip(), validate=True)) == 32 for k in raw.split(","))
except (binascii.Error, ValueError):
    ok = False
sys.exit(0 if ok else 1)' || bad "auth.env GITHUB_TOKEN_ENCRYPTION_KEYS must be base64 32-byte keys (comma list)"

# Customer credential seal (Azure client secret, bring-your-own Kubernetes token): required once
# anything can store one, and always well-formed when present. Checked without printing it.
provider_keys="$(val "$dir/infrastructure.env" PROVIDER_CREDENTIAL_ENCRYPTION_KEYS)"
real_providers="$(val "$dir/infrastructure.env" REAL_PROVISIONING_PROVIDERS)"
if [ -n "$provider_keys" ] || [ -n "$real_providers" ]; then
    printf '%s' "$provider_keys" | python3 -c '
import base64, binascii, sys
raw = sys.stdin.read().strip()
try:
    ok = bool(raw) and all(len(base64.b64decode(k.strip(), validate=True)) == 32 for k in raw.split(","))
except (binascii.Error, ValueError):
    ok = False
sys.exit(0 if ok else 1)' || bad "infrastructure.env PROVIDER_CREDENTIAL_ENCRYPTION_KEYS must be base64 32-byte keys (comma list); it is required once REAL_PROVISIONING_PROVIDERS lists a provider"
fi
# Beta providers for real (docs/MULTICLOUD_REAL.md): known ids only, the same list in both Django
# services (one decides what customers can create, the other what it deploys), and GCP's only trust is
# keyless, so it needs Launchpad's OIDC issuer.
app_real_providers="$(val "$dir/application.env" REAL_PROVISIONING_PROVIDERS)"
norm_providers() { tr ',' '\n' <<<"$1" | tr -d ' ' | tr '[:upper:]' '[:lower:]' | grep -v '^$' | sort -u | tr '\n' ',' ; }
for p in $(tr ',' ' ' <<<"$real_providers"); do
    case "$(tr '[:upper:]' '[:lower:]' <<<"$p")" in
        gcp|azure|byo) ;;
        *) bad "infrastructure.env REAL_PROVISIONING_PROVIDERS lists '$p'; known opt-in providers are gcp, azure, byo" ;;
    esac
done
[ "$(norm_providers "$real_providers")" = "$(norm_providers "$app_real_providers")" ] \
    || bad "REAL_PROVISIONING_PROVIDERS must be the same in infrastructure.env and application.env"
if grep -qi '\bgcp\b' <<<"$real_providers"; then
    { [ -n "$(val "$dir/infrastructure.env" LAUNCHPAD_OIDC_ISSUER)" ] && [ -n "$(val "$dir/infrastructure.env" LAUNCHPAD_OIDC_SIGNING_KEYS)" ]; } \
        || bad "infrastructure.env REAL_PROVISIONING_PROVIDERS lists gcp, which needs LAUNCHPAD_OIDC_ISSUER and LAUNCHPAD_OIDC_SIGNING_KEYS (keyless is its only trust)"
fi
# Buildpacks (builds without a Dockerfile, docs/BUILDPACKS.md): off by default and never run in a real
# CodeBuild project yet. One decides what the dashboard offers, the other what builds run, so they must agree.
bp_infra="$(val "$dir/infrastructure.env" BUILDPACKS_ENABLED | tr '[:upper:]' '[:lower:]')"
bp_app="$(val "$dir/application.env" BUILDPACKS_ENABLED | tr '[:upper:]' '[:lower:]')"
[ "${bp_infra:-false}" = "${bp_app:-false}" ] \
    || bad "BUILDPACKS_ENABLED must be the same in infrastructure.env and application.env"
case "$(val "$dir/infrastructure.env" AZURE_DEFAULT_TRUST_MODE)" in
    ''|web_identity|consent|client_secret) ;;
    *) bad "infrastructure.env AZURE_DEFAULT_TRUST_MODE must be web_identity, consent or client_secret" ;;
esac
if [ -n "$real_providers" ] && [[ "$(val "$dir/infrastructure.env" VM_ENABLED | tr '[:upper:]' '[:lower:]')" = true ]]; then
    echo "WARN: VM_ENABLED=true also offers the GCE and Azure VM Docker-host targets, which have no real runtime yet (only AWS EC2 does); deploys to them are refused" >&2
fi
# Managed databases on EC2 (docs/EC2_DATABASES.md): one value in both services, and a reminder while it is on.
ec2_db_infra="$(val "$dir/infrastructure.env" EC2_DATABASES_ENABLED | tr '[:upper:]' '[:lower:]')"
ec2_db_app="$(val "$dir/application.env" EC2_DATABASES_ENABLED | tr '[:upper:]' '[:lower:]')"
[ "${ec2_db_infra:-false}" = "${ec2_db_app:-false}" ] \
    || bad "EC2_DATABASES_ENABLED must be the same in infrastructure.env and application.env"
if [ "$ec2_db_infra" = true ]; then
    echo "WARN: EC2_DATABASES_ENABLED=true offers managed databases on EC2 (Docker host), which has never run on a real account" >&2
fi
infra_previews="$(val "$dir/infrastructure.env" PREVIEW_DEPLOYMENTS_ENABLED | tr '[:upper:]' '[:lower:]')"
app_previews="$(val "$dir/application.env" PREVIEW_DEPLOYMENTS_ENABLED | tr '[:upper:]' '[:lower:]')"
[ "${infra_previews:-false}" = "${app_previews:-false}" ] \
    || bad "PREVIEW_DEPLOYMENTS_ENABLED must be the same in infrastructure.env and application.env"
if [ "$infra_previews" = true ]; then
    echo "WARN: PREVIEW_DEPLOYMENTS_ENABLED=true lets applications that opt in deploy a billed copy of themselves per pull request in the customer's account (capped, expiring); unproven on a real account" >&2
fi
infra_sources="$(val "$dir/infrastructure.env" SOURCE_PROVIDERS_ENABLED | tr '[:upper:]' '[:lower:]')"
app_sources="$(val "$dir/application.env" SOURCE_PROVIDERS_ENABLED | tr '[:upper:]' '[:lower:]')"
[ "${infra_sources:-false}" = "${app_sources:-false}" ] \
    || bad "SOURCE_PROVIDERS_ENABLED must be the same in infrastructure.env and application.env"
if [ "$app_sources" = true ]; then
    echo "WARN: SOURCE_PROVIDERS_ENABLED=true lets users deploy from GitLab and Bitbucket with pasted access tokens; mock-verified only, never run against real gitlab.com or bitbucket.org" >&2
fi
infra_fixes="$(val "$dir/infrastructure.env" FIX_PULL_REQUESTS_ENABLED | tr '[:upper:]' '[:lower:]')"
app_fixes="$(val "$dir/application.env" FIX_PULL_REQUESTS_ENABLED | tr '[:upper:]' '[:lower:]')"
[ "${infra_fixes:-false}" = "${app_fixes:-false}" ] \
    || bad "FIX_PULL_REQUESTS_ENABLED must be the same in infrastructure.env and application.env"
if [ "$app_fixes" = true ]; then
    echo "WARN: FIX_PULL_REQUESTS_ENABLED=true lets users have Launchpad open pull requests in their own repositories; verified only against fake GitHub, GitLab and Bitbucket servers" >&2
fi
# GitLab and Bitbucket sign-in (docs/SIGN_IN_METHODS.md): the flag is in auth.env and infrastructure.env (Settings offers the
# connection); credentials are only needed, and only checked, when the flag is on.
for provider in GITLAB BITBUCKET; do
    auth_flag="$(val "$dir/auth.env" "${provider}_SIGNIN_ENABLED" | tr '[:upper:]' '[:lower:]')"
    infra_flag="$(val "$dir/infrastructure.env" "${provider}_SIGNIN_ENABLED" | tr '[:upper:]' '[:lower:]')"
    [ "${auth_flag:-false}" = "${infra_flag:-false}" ] \
        || bad "${provider}_SIGNIN_ENABLED must be the same in auth.env and infrastructure.env"
    if [ "$auth_flag" = true ]; then
        { [ -n "$(val "$dir/auth.env" "${provider}_CLIENT_ID")" ] && [ -n "$(val "$dir/auth.env" "${provider}_CLIENT_SECRET")" ]; } \
            || bad "auth.env ${provider}_SIGNIN_ENABLED=true needs ${provider}_CLIENT_ID and ${provider}_CLIENT_SECRET"
        echo "WARN: ${provider}_SIGNIN_ENABLED=true; mock-verified only, never run against the real service" >&2
    fi
done
# Background workers and cron jobs (docs/BACKGROUND_JOBS.md): one value in both services.
jobs_infra="$(val "$dir/infrastructure.env" BACKGROUND_JOBS_ENABLED | tr '[:upper:]' '[:lower:]')"
jobs_app="$(val "$dir/application.env" BACKGROUND_JOBS_ENABLED | tr '[:upper:]' '[:lower:]')"
[ "${jobs_infra:-false}" = "${jobs_app:-false}" ] \
    || bad "BACKGROUND_JOBS_ENABLED must be the same in infrastructure.env and application.env"
if [ "$jobs_infra" = true ]; then
    echo "WARN: BACKGROUND_JOBS_ENABLED=true offers workers and cron jobs, which have never run on a real account" >&2
fi
# Azure consent onboarding (optional): both values or neither; the certificate is a sealed value or a
# file reference, never an inline PEM. Checked without printing either.
azure_app="$(val "$dir/infrastructure.env" AZURE_PLATFORM_CLIENT_ID)"
azure_cert="$(val "$dir/infrastructure.env" AZURE_PLATFORM_CERTIFICATE)"
if [ -n "$azure_app$azure_cert" ]; then
    [[ "$azure_app" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] \
        || bad "infrastructure.env AZURE_PLATFORM_CLIENT_ID must be the app's GUID when AZURE_PLATFORM_CERTIFICATE is set"
    case "$azure_cert" in
        enc:v1:*|file:/*) ;;
        *) bad "infrastructure.env AZURE_PLATFORM_CERTIFICATE must be enc:v1:... (sealed PEM) or file:/path, never an inline PEM" ;;
    esac
    [ -n "$provider_keys" ] || [[ "$azure_cert" == file:* ]] \
        || bad "infrastructure.env AZURE_PLATFORM_CERTIFICATE is sealed, so PROVIDER_CREDENTIAL_ENCRYPTION_KEYS must be set"
    [ -n "$(val "$dir/infrastructure.env" AZURE_CONSENT_REDIRECT_URI)" ] \
        || bad "infrastructure.env AZURE_CONSENT_REDIRECT_URI is required with AZURE_PLATFORM_CLIENT_ID (the redirect registered on the app)"
fi
# Launchpad's OIDC issuer (keyless trust): both or neither; the issuer is the dashboard origin the
# discovery document is served from; keys are sealed or file references, never inline. Not printed.
oidc_issuer="$(val "$dir/infrastructure.env" LAUNCHPAD_OIDC_ISSUER)"
oidc_keys="$(val "$dir/infrastructure.env" LAUNCHPAD_OIDC_SIGNING_KEYS)"
if [ -n "$oidc_issuer$oidc_keys" ]; then
    [[ "$oidc_issuer" =~ ^https://[a-z0-9.-]+$ ]] \
        || bad "infrastructure.env LAUNCHPAD_OIDC_ISSUER must be a lowercase https origin with no port, path or trailing slash"
    site="$(grep -E '^SITE_ADDRESS=' "$dir/../.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)"
    if [[ "$site" =~ ^[a-z0-9.-]+\.[a-z]+$ ]] && [ "$oidc_issuer" != "https://$site" ]; then
        bad "infrastructure.env LAUNCHPAD_OIDC_ISSUER must be https://$site (SITE_ADDRESS serves /.well-known/*)"
    fi
    [ -n "$oidc_keys" ] || bad "infrastructure.env LAUNCHPAD_OIDC_SIGNING_KEYS is required with LAUNCHPAD_OIDC_ISSUER"
    IFS=',' read -r -a _oidc_entries <<< "$oidc_keys"
    for e in "${_oidc_entries[@]}"; do
        e="${e// /}"
        case "$e" in
            enc:v1:*) [ -n "$provider_keys" ] \
                || bad "infrastructure.env LAUNCHPAD_OIDC_SIGNING_KEYS is sealed, so PROVIDER_CREDENTIAL_ENCRYPTION_KEYS must be set" ;;
            file:/*) ;;
            *CHANGE_ME*) ;;
            *) bad "infrastructure.env LAUNCHPAD_OIDC_SIGNING_KEYS entries must be enc:v1:... (sealed PEM) or file:/path, never an inline PEM" ;;
        esac
    done
fi
[ -z "$(val "$dir/infrastructure.env" LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS)" ] \
    || bad "infrastructure.env sets LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS: a test-only switch that lets Launchpad dial private cluster addresses"

# Token lifetimes (jsonwebtoken/ms syntax): the access token must be short (sign-out only
# revokes refresh tokens) and shorter than the refresh token.
python3 - "$(val "$dir/auth.env" JWT_EXPIRES_IN)" "$(val "$dir/auth.env" JWT_REFRESH_EXPIRES_IN)" <<'PY' || bad "auth.env JWT_EXPIRES_IN must be at most 1h and shorter than JWT_REFRESH_EXPIRES_IN (e.g. 15m and 30d)"
import re, sys
units = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
def secs(v):
    m = re.fullmatch(r"(\d+)\s*([smhdw]?)", v.strip())
    return int(m.group(1)) * units[m.group(2)] if m else None
a, r = secs(sys.argv[1]), secs(sys.argv[2])
sys.exit(0 if a is not None and r is not None and a <= 3600 and a < r else 1)
PY

# Each service's own DB password must match the one the postgres roles are created with.
pwmatch() { # env-file key data-key
    local a b
    a="$(val "$dir/$1" "$2")"; b="$(val "$dir/data.env" "$3")"
    [ -z "$b" ] || [[ "$a" == *"$b"* ]] || bad "$1 $2 does not contain data.env $3"
}
pwmatch auth.env AUTH_DB_URL AUTH_DB_PASSWORD
pwmatch application.env APPLICATION_DB_URL APPLICATION_DB_PASSWORD
pwmatch infrastructure.env INFRASTRUCTURE_DB_URL INFRASTRUCTURE_DB_PASSWORD
pwmatch payment.env PAYMENTS_DB_URL PAYMENTS_DB_PASSWORD
[ "$legacy_dns" = 1 ] && pwmatch dns-writer.env INFRASTRUCTURE_DB_URL DNS_WRITER_DB_PASSWORD
pwmatch user.env USER_DB_URL MYSQL_PASSWORD
pwmatch notification.env MONGODB_URL NOTIFICATIONS_MONGO_PASSWORD
pwmatch gateway.env REDIS_URL GATEWAY_REDIS_PASSWORD
[ "$legacy_dns" = 1 ] && pwmatch dns-writer.env REDIS_PASSWORD DNS_WRITER_REDIS_PASSWORD
pwmatch auth.env RABBITMQ_URL RABBITMQ_AUTH_PASSWORD
pwmatch user.env RABBITMQ_URL RABBITMQ_USER_PASSWORD
pwmatch notification.env RABBITMQ_URL RABBITMQ_NOTIFICATION_PASSWORD
pwmatch application.env RABBITMQ_URL RABBITMQ_APPLICATION_PASSWORD
pwmatch infrastructure.env RABBITMQ_URL RABBITMQ_INFRASTRUCTURE_PASSWORD
pwmatch payment.env RABBITMQ_URL RABBITMQ_PAYMENT_PASSWORD
[ "$legacy_dns" = 1 ] && pwmatch dns-writer.env RABBITMQ_URL RABBITMQ_DNS_WRITER_PASSWORD
for f in auth notification application infrastructure payment; do
    a="$(val "$dir/$f.env" REDIS_PASSWORD)"; b="$(val "$dir/data.env" REDIS_PASSWORD)"
    [ -z "$a" ] || [ "$a" = "$b" ] || bad "$f.env REDIS_PASSWORD != data.env REDIS_PASSWORD"
done

# Isolation rules.
[ "$legacy_dns" != 1 ] || [ "$(val "$dir/dns-writer.env" REDIS_USERNAME)" = "launchpad_dns_writer" ] \
    || bad "dns-writer.env REDIS_USERNAME must be launchpad_dns_writer (its limited Redis ACL user)"
for f in gateway auth user notification application infrastructure payment; do
    grep -qE '^PLATFORM_DNS_' "$dir/$f.env" 2>/dev/null && bad "$f.env must not contain PLATFORM_DNS_*"
done
grep -qE '^(JWT_SECRET|INTERNAL_API_TOKEN|AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|AWS_PROFILE)=' "$dir/dns-writer.env" 2>/dev/null \
    && bad "dns-writer.env must not contain JWT_SECRET, INTERNAL_API_TOKEN or AWS credential variables"
for f in gateway user notification auth payment; do
    grep -qE '^AWS_(ACCESS|SECRET)' "$dir/$f.env" 2>/dev/null \
        && bad "$f.env must not hold the platform AWS keys (only application and infrastructure do)"
done
for f in "$dir"/*.env; do
    [ "$(stat -c %a "$f")" = "600" ] || bad "$(basename "$f") must be mode 600"
done

# Public URLs must be https and agree.
for f in auth.env payment.env application.env; do
    for k in GATEWAY_URL FRONTEND_URL PUBLIC_GATEWAY_URL PUBLIC_BACKEND_URL; do
        v="$(val "$dir/$f" "$k")"
        [ -z "$v" ] || [[ "$v" == https://* ]] || bad "$f $k must be https (got $v)"
    done
done
for k in GATEWAY_URL FRONTEND_URL; do
    v="$(val "$dir/auth.env" "$k")"
    [[ "$v" =~ ^https://[^/?#]+$ ]] || bad "auth.env $k must be a non-empty https origin with no path (got '$v')"
done
v="$(val "$dir/notification.env" AUTH_SERVICE_URL)"; [[ "$v" == */api ]] || bad "notification AUTH_SERVICE_URL must end in /api"
v="$(val "$dir/infrastructure.env" LAUNCHPAD_PLATFORM_PRINCIPAL_ARN)"
if [ "$keyless" != 1 ] || { [ -n "$v" ] && [[ "$v" != *CHANGE_ME* ]]; }; then
    [[ "$v" =~ ^arn:aws:iam::[0-9]{12}:user/[^/]+$ ]] || bad "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN must be an IAM user ARN"
fi
case "$(val "$dir/infrastructure.env" AWS_DEFAULT_TRUST_MODE)" in
    ''|web_identity|external_id) ;;
    *) bad "infrastructure.env AWS_DEFAULT_TRUST_MODE must be web_identity or external_id" ;;
esac
for f in gateway.env application.env infrastructure.env payment.env; do
    d="$(val "$dir/$f" DEBUG)"; [ "${d,,}" = "false" ] || bad "$f DEBUG must be False"
done

# Mock AWS must be impossible on the production stack. docker-compose.prod.yml sets
# DEPLOY_ENV=production (from .env, default production) in every process that reads MODE.
deploy_env="${DEPLOY_ENV:-$(grep -E '^DEPLOY_ENV=' "$dir/../.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)}"
deploy_env="${deploy_env:-production}"
is_placeholder() {
    local v="${1,,}"
    [ -z "$v" ] || [[ "$v" == *change_me* || "$v" == test-* || "$v" == *123456789012* || "$v" == *000000000000* ]] \
        || [[ "$v" =~ ^(test|dev|mock|none|placeholder|changeme|your_aws_access_key|your_aws_secret_key)$ ]]
}
platform_vars() {
    case "$1" in
        # Images build in the customer's account; the legacy platform builder's values matter
        # only while LEGACY_PLATFORM_BUILDER_ENABLED is set.
        application.env)
            echo AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
            local legacy
            legacy="$(val "$dir/application.env" LEGACY_PLATFORM_BUILDER_ENABLED)"
            if [[ "${legacy,,}" =~ ^(1|true|yes)$ ]]; then
                echo PLATFORM_BUILDER_SOURCE_BUCKET PLATFORM_BUILDER_LAUNCHER_ROLE_ARN PLATFORM_BUILDER_CLUSTER \
                    PLATFORM_BUILDER_TASK_DEFINITION PLATFORM_BUILDER_SUBNET_IDS PLATFORM_BUILDER_SECURITY_GROUP_ID \
                    PLATFORM_BUILDER_LOG_GROUP
            fi ;;
        infrastructure.env) echo AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY LAUNCHPAD_PLATFORM_PRINCIPAL_ARN ;;
        dns-writer.env) echo PLATFORM_DNS_ZONE_ID PLATFORM_DNS_ACCOUNT_ID PLATFORM_DNS_ACCESS_KEY_ID \
            PLATFORM_DNS_SECRET_ACCESS_KEY ;;
    esac
}
if [ "$deploy_env" != production ]; then
    [ "${LAUNCHPAD_TEST_HOST:-0}" = 1 ] \
        || bad ".env DEPLOY_ENV=$deploy_env is for disposable test hosts only (deploy with LAUNCHPAD_TEST_HOST=1), or set DEPLOY_ENV=production"
    # Only two profiles exist; a typo such as "prod" would silently drop the production guard.
    [ "$deploy_env" = demo ] || bad ".env DEPLOY_ENV must be production or demo (got '$deploy_env')"
    # Demo is MODE=dev in both Django services (every cloud call simulated, set-demo-mode.sh) or
    # MODE=prod in both (the Floci emulator lane). A mix half-mocks a deploy.
    ma="$(val "$dir/application.env" MODE)"; mi="$(val "$dir/infrastructure.env" MODE)"
    [ "${ma,,}" = "${mi,,}" ] \
        || bad "application.env MODE ($ma) and infrastructure.env MODE ($mi) must match in demo (set-demo-mode.sh sets both to dev)"
else
    guarded="application.env infrastructure.env"
    [ "$legacy_dns" = 1 ] && guarded="$guarded dns-writer.env"
    for f in $guarded; do
        m="$(val "$dir/$f" MODE)"
        [ "${m,,}" = prod ] || bad "$f MODE must be prod on the production stack (got '${m}'); MODE=dev mocks AWS"
        [ -z "$(val "$dir/$f" AWS_ENDPOINT_URL)" ] || bad "$f must not set AWS_ENDPOINT_URL (an AWS emulator) in production"
        for ov in $(grep -oE '^[[:space:]]*(export[[:space:]]+)?CLOUD_API_ENDPOINT_URL_[A-Za-z0-9_]+=[^[:space:]"]' "$dir/$f" 2>/dev/null | grep -oE 'CLOUD_API_ENDPOINT_URL_[A-Za-z0-9_]+'); do
            bad "$f must not set $ov (a cloud API emulator, deployment-services/fakecloud) in production"
        done
        placeholders=""
        for k in $(platform_vars "$f"); do
            keyless_optional "$f" "$k" && continue
            is_placeholder "$(val "$dir/$f" "$k")" && placeholders="$placeholders $k"
        done
        if [ -n "$placeholders" ]; then
            a="$(val "$dir/$f" ALLOW_NO_PLATFORM_AWS)"
            if [[ "${a,,}" =~ ^(1|true|yes)$ ]]; then
                echo "WARN: $f has placeholder platform AWS values (ALLOW_NO_PLATFORM_AWS=1): onboarding and deploys are refused until they are real:$placeholders" >&2
            else
                bad "$f has placeholder platform AWS values:$placeholders (set real values, or ALLOW_NO_PLATFORM_AWS=1 to run without platform AWS)"
            fi
        fi
    done
fi

# A connector token is base64 JSON {"a": account, "t": tunnel id, "s": secret}. Checked without
# ever printing it.
if [ "$edge" = tunnel ]; then
    val "$dir/cloudflared.env" TUNNEL_TOKEN | python3 -c '
import base64, json, sys
try:
    tok = json.loads(base64.b64decode(sys.stdin.read().strip() + "=="))
    sys.exit(0 if all(tok.get(k) for k in ("a", "t", "s")) else 1)
except Exception:
    sys.exit(1)' || bad "cloudflared.env TUNNEL_TOKEN is not a Cloudflare tunnel connector token"
fi

[ "$fail" = 0 ] && echo "env OK ($edge mode, DEPLOY_ENV=$deploy_env)"
exit "$fail"
