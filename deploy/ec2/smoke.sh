#!/usr/bin/env bash
# Post-deploy checks. Exits non-zero on the first failure's summary; run by deploy.sh and
# usable on its own. Anything needing a logged-in user or real AWS is in RUNBOOK.md.
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")" || exit 1
C="docker compose -f docker-compose.prod.yml"
HOST="${SITE_ADDRESS:-$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-)}"
CURL="curl ${SMOKE_CURL_OPTS:-}"
fail=0
check() { # name, command...
    local name="$1"; shift
    if "$@" >/dev/null 2>&1; then echo "ok    $name"; else echo "FAIL  $name"; fail=1; fi
}

check tls-redirect      bash -c "$CURL -sI -m 10 http://$HOST/ | grep -qiE '^HTTP/.* (301|302|307|308)'"
check tls-valid-chain   bash -c "$CURL -sS -m 10 -o /dev/null https://$HOST/"
check hsts-header       bash -c "$CURL -sI -m 10 https://$HOST/ | grep -qi '^strict-transport-security'"
check gateway-health    bash -c "$CURL -sS -m 10 https://$HOST/api/health | grep -qiE 'ok|healthy|up'"
check dashboard-served  bash -c "$CURL -sS -m 10 https://$HOST/ | grep -qi '<html'"
check no-unhealthy      bash -c "! $C ps --format '{{.Name}} {{.Health}}' | grep -E ' (unhealthy|starting)\$'"
check only-caddy-publishes bash -c "[ \"\$($C ps --format '{{.Name}} {{.Publishers}}' | grep -E '[0-9]+->' | grep -vc '^launchpad-caddy-')\" = 0 ]"
check host-listens-only-expected bash -c "! ss -ltn | awk 'NR>1{print \$4}' | grep -vE ':(22|80|443|53)\$|^(127\\.|\\[::1\\])'"
check oauth-redirect-https bash -c "$CURL -s -o /dev/null -D - -m 10 https://$HOST/api/user/login | grep -i '^location:' | grep -qi 'redirect_uri=https'"
check oauth-state-cookie-secure bash -c "$CURL -s -o /dev/null -D - -m 10 https://$HOST/api/user/login | grep -i '^set-cookie: __Host-' | grep -qi 'secure'"
check onboarding-callback-reachable bash -c "code=\$($CURL -s -o /dev/null -w '%{http_code}' -m 10 -X POST -H 'content-type: application/json' -d '{}' https://$HOST/api/infrastructures/onboarding/callback); [[ \$code == 4* ]]"
check caddy-address-is-what-gateway-trusts bash -c "trusted=\$($C exec -T gateway printenv FORWARDED_ALLOW_IPS | tr -d '\\r'); $C exec -T gateway python -c \"import socket,sys; sys.exit(0 if socket.gethostbyname('caddy')=='\$trusted' else 1)\""
check rate-limiter-not-failing-open bash -c "$CURL -s -o /dev/null -m 10 https://$HOST/api/user/login; sleep 1; ! $C logs --since 1m gateway 2>&1 | grep -q 'Rate limiting error'"
check gateway-reaches-django bash -c "$C exec -T gateway python -c \"import urllib.request; urllib.request.urlopen('http://application-service:8002/health', timeout=5)\""
check imds-unreachable-from-containers bash -c "! $C exec -T gateway python -c \"import urllib.request; urllib.request.urlopen('http://169.254.169.254/latest/meta-data/', timeout=2)\""
check dns-writer-has-no-shared-secrets bash -c "[ \"\$($C exec -T dns-writer env | grep -cE '^(JWT_SECRET|INTERNAL_API_TOKEN|AWS_ACCESS|AWS_SECRET)')\" = 0 ]"
check others-have-no-dns-keys bash -c "[ \"\$($C exec -T infrastructure-service env | grep -c '^PLATFORM_DNS_')\" = 0 ]"
check worker-private-shm bash -c "$C exec -T infrastructure-worker df -h /dev/shm | grep -q '2.0G'"

[ "$fail" = 0 ] && echo "smoke OK" || { echo "smoke FAILED" >&2; exit 1; }
