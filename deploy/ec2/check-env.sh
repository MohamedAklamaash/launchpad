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

# Edge mode decides whether cloudflared.env is required (see lib.sh).
edge="${EDGE_MODE:-$(grep -E '^EDGE_MODE=' "$dir/../.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)}"
edge="${edge:-direct}"

for tpl in "$here"/env/*.env.example; do
    name="$(basename "$tpl" .example)"
    [ "$name" = cloudflared.env ] && [ "$edge" != tunnel ] && continue
    real="$dir/$name"
    [ -f "$real" ] || { bad "$name missing"; continue; }
    while IFS= read -r line; do
        case "$line" in ''|\#*) continue ;; esac
        key="${line%%=*}"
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
same PLATFORM_BASE_DOMAIN application.env infrastructure.env dns-writer.env
same EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS auth.env infrastructure.env
same GITHUB_TOKEN_ENCRYPTION_KEYS auth.env application.env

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
pwmatch dns-writer.env INFRASTRUCTURE_DB_URL DNS_WRITER_DB_PASSWORD
pwmatch user.env USER_DB_URL MYSQL_PASSWORD
pwmatch notification.env MONGODB_URL NOTIFICATIONS_MONGO_PASSWORD
pwmatch gateway.env REDIS_URL GATEWAY_REDIS_PASSWORD
pwmatch dns-writer.env REDIS_PASSWORD DNS_WRITER_REDIS_PASSWORD
pwmatch auth.env RABBITMQ_URL RABBITMQ_AUTH_PASSWORD
pwmatch user.env RABBITMQ_URL RABBITMQ_USER_PASSWORD
pwmatch notification.env RABBITMQ_URL RABBITMQ_NOTIFICATION_PASSWORD
pwmatch application.env RABBITMQ_URL RABBITMQ_APPLICATION_PASSWORD
pwmatch infrastructure.env RABBITMQ_URL RABBITMQ_INFRASTRUCTURE_PASSWORD
pwmatch payment.env RABBITMQ_URL RABBITMQ_PAYMENT_PASSWORD
pwmatch dns-writer.env RABBITMQ_URL RABBITMQ_DNS_WRITER_PASSWORD
for f in auth notification application infrastructure payment; do
    a="$(val "$dir/$f.env" REDIS_PASSWORD)"; b="$(val "$dir/data.env" REDIS_PASSWORD)"
    [ -z "$a" ] || [ "$a" = "$b" ] || bad "$f.env REDIS_PASSWORD != data.env REDIS_PASSWORD"
done

# Isolation rules.
[ "$(val "$dir/dns-writer.env" REDIS_USERNAME)" = "launchpad_dns_writer" ] \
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
[[ "$v" =~ ^arn:aws:iam::[0-9]{12}:user/[^/]+$ ]] || bad "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN must be an IAM user ARN"
for f in gateway.env application.env infrastructure.env payment.env; do
    d="$(val "$dir/$f" DEBUG)"; [ "${d,,}" = "false" ] || bad "$f DEBUG must be False"
done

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

[ "$fail" = 0 ] && echo "env OK ($edge mode)"
exit "$fail"
