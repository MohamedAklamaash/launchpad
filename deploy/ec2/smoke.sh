#!/usr/bin/env bash
# Post-deploy checks. Exits non-zero on the first failure's summary; run by deploy.sh and
# usable on its own. Anything needing a logged-in user or real AWS is in RUNBOOK.md.
#
#   SMOKE_URL            base URL to probe (default https://$SITE_ADDRESS)
#   SMOKE_CURL_OPTS      extra curl options (e.g. -k on a test host without a real certificate)
#   SMOKE_ALLOWED_PORTS  extra host listening ports to accept, as a regex alternation (e.g. 5355|8080)
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")" || exit 1
# shellcheck source=lib.sh
. ./lib.sh
HOST="${SITE_ADDRESS:-$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-)}"
BASE="${SMOKE_URL:-https://$HOST}"
BASE="${BASE%/}"
CURL="curl ${SMOKE_CURL_OPTS:-}"
CLOUDFLARED_IP="${CLOUDFLARED_IP:-$(grep -E '^CLOUDFLARED_IP=' .env | cut -d= -f2- || true)}"
CLOUDFLARED_IP="${CLOUDFLARED_IP:-172.30.0.3}"
SPOOF_IP=198.51.100.7   # TEST-NET-2: never a real client
fail=0
check() { # name, command...
    local name="$1"; shift
    if "$@" >/dev/null 2>&1; then echo "ok    $name"; else echo "FAIL  $name"; fail=1; fi
}

# Rate-limit buckets live in the gateway's Redis database (db 2, see gateway.env REDIS_URL).
bucket_exists() {
    [ "$($C exec -T redis sh -c 'redis-cli -a "$REDIS_PASSWORD" --no-auth-warning -n 2 exists "rate_limit:$1"' sh "$1" | tr -d '\r')" = 1 ]
}

# A request through Cloudflare must land in the bucket of the IP Cloudflare saw (its own
# /cdn-cgi/trace on the same hostname reports that IP), never in cloudflared's.
tunnel_buckets_by_real_ip() {
    local ip
    ip="$($CURL -s -m 10 "$BASE/cdn-cgi/trace" | sed -n 's/^ip=//p')"
    [ -n "$ip" ] || return 1
    $CURL -s -o /dev/null -m 10 -H "X-Forwarded-For: $SPOOF_IP" "$BASE/api/user/login"
    bucket_exists "$ip" && ! bucket_exists "$CLOUDFLARED_IP" && ! bucket_exists "$SPOOF_IP"
}

# Any edge-network peer other than cloudflared is untrusted: its CF-Connecting-IP /
# X-Forwarded-For must be ignored, so the request is bucketed under its own address.
caddy_ignores_untrusted_forwarding() {
    local gw_ip
    gw_ip="$(docker inspect -f '{{with index .NetworkSettings.Networks "'"$COMPOSE_PROJECT_NAME"'_edge"}}{{.IPAddress}}{{end}}' "$($C ps -q gateway)")"
    [ -n "$gw_ip" ] || return 1
    $C exec -T gateway python -c "
import urllib.request as u, urllib.error as e
r = u.Request('http://caddy/api/user/login', headers={'CF-Connecting-IP': '$SPOOF_IP', 'X-Forwarded-For': '$SPOOF_IP'})
try: u.urlopen(r, timeout=5)
except e.HTTPError: pass" || return 1
    bucket_exists "$gw_ip" && ! bucket_exists "$SPOOF_IP"
}

# Caddy redirects plain http only when cloudflared says so; a forged X-Forwarded-Proto from
# another peer is not honoured.
caddy_ignores_untrusted_proto() {
    $C exec -T gateway python -c "
import sys, urllib.request as u
class NoRedirect(u.HTTPRedirectHandler):
    def redirect_request(self, *a): return None
o = u.build_opener(NoRedirect)
try: code = o.open(u.Request('http://caddy/api/health', headers={'X-Forwarded-Proto': 'http'}), timeout=5).status
except Exception as x: code = getattr(x, 'code', 0)
sys.exit(0 if code == 200 else 1)"
}

if [ "$EDGE_MODE" = direct ]; then
    check tls-redirect      bash -c "$CURL -sI -m 10 http://$HOST/ | grep -qiE '^HTTP/.* (301|302|307|308)'"
    check tls-valid-chain   bash -c "$CURL -sS -m 10 -o /dev/null $BASE/"
    check only-caddy-publishes bash -c "[ \"\$($C ps --format '{{.Name}} {{.Publishers}}' | grep -E '[0-9]+->' | grep -vc \"^\$COMPOSE_PROJECT_NAME-caddy-\")\" = 0 ]"
    listen_ok='22|80|443|53'
else
    check cloudflared-connected bash -c "$C exec -T gateway python -c \"import urllib.request; urllib.request.urlopen('http://cloudflared:2000/ready', timeout=5)\""
    check nothing-publishes bash -c "[ \"\$($C ps --format '{{.Name}} {{.Publishers}}' | grep -cE '[0-9]+->')\" = 0 ]"
    check https-through-tunnel bash -c "$CURL -sS -m 10 -o /dev/null $BASE/"
    check client-ip-is-real-through-tunnel tunnel_buckets_by_real_ip
    check caddy-ignores-untrusted-forwarding caddy_ignores_untrusted_forwarding
    check caddy-ignores-untrusted-proto caddy_ignores_untrusted_proto
    listen_ok='22|53'
fi
[ -z "${SMOKE_ALLOWED_PORTS:-}" ] || listen_ok="$listen_ok|$SMOKE_ALLOWED_PORTS"
check host-listens-only-expected bash -c "! ss -ltn | awk 'NR>1{print \$4}' | grep -vE ':($listen_ok)\$|^(127\\.|\\[::1\\])'"

check hsts-header       bash -c "$CURL -sI -m 10 $BASE/ | grep -qi '^strict-transport-security'"
check gateway-health    bash -c "$CURL -sS -m 10 $BASE/api/health | grep -qiE 'ok|healthy|up'"
check dashboard-served  bash -c "$CURL -sS -m 10 $BASE/ | grep -qi '<html'"
check no-unhealthy      bash -c "! $C ps --format '{{.Name}} {{.Health}}' | grep -E ' (unhealthy|starting)\$'"
check oauth-redirect-https bash -c "$CURL -s -o /dev/null -D - -m 10 $BASE/api/user/login | grep -i '^location:' | grep -qi 'redirect_uri=https'"
check oauth-state-cookie-secure bash -c "$CURL -s -o /dev/null -D - -m 10 $BASE/api/user/login | grep -i '^set-cookie: __Host-' | grep -qi 'secure'"
check onboarding-callback-reachable bash -c "code=\$($CURL -s -o /dev/null -w '%{http_code}' -m 10 -X POST -H 'content-type: application/json' -d '{}' $BASE/api/infrastructures/onboarding/callback); [[ \$code == 4* ]]"
check caddy-address-is-what-gateway-trusts bash -c "trusted=\$($C exec -T gateway printenv FORWARDED_ALLOW_IPS | tr -d '\\r'); $C exec -T gateway python -c \"import socket,sys; sys.exit(0 if socket.gethostbyname('caddy')=='\$trusted' else 1)\""
check rate-limiter-not-failing-open bash -c "$CURL -s -o /dev/null -m 10 $BASE/api/user/login; sleep 1; ! $C logs --since 1m gateway 2>&1 | grep -q 'Rate limiting error'"
check gateway-reaches-django bash -c "$C exec -T gateway python -c \"import urllib.request; urllib.request.urlopen('http://application-service:8002/health', timeout=5)\""
check imds-unreachable-from-containers bash -c "! $C exec -T gateway python -c \"import urllib.request; urllib.request.urlopen('http://169.254.169.254/latest/meta-data/', timeout=2)\""
# The dns-writer is the legacy platform-zone writer (compose profile legacy-dns): checked only when it runs.
if grep -qx dns-writer <<<"$($C ps --services --status running 2>/dev/null)"; then
    check dns-writer-has-no-shared-secrets bash -c "[ \"\$($C exec -T dns-writer env | grep -cE '^(JWT_SECRET|INTERNAL_API_TOKEN|AWS_ACCESS|AWS_SECRET)')\" = 0 ]"
fi
check others-have-no-dns-keys bash -c "[ \"\$($C exec -T infrastructure-service env | grep -c '^PLATFORM_DNS_')\" = 0 ]"
check worker-private-shm bash -c "$C exec -T infrastructure-worker df -h /dev/shm | grep -q '2.0G'"

[ "$fail" = 0 ] && echo "smoke OK" || { echo "smoke FAILED" >&2; exit 1; }
