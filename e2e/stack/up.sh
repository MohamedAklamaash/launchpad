#!/usr/bin/env bash
# Bring up (or top up) the demo stack ($E2E_PROJECT, default lp-e2e) on a test host and mint one sign-in per worker.
# Run from a checkout on the host: e2e/stack/up.sh   (run-remote.sh does this for you)
#   E2E_WORKERS (default 2)  sessions to mint, one per Playwright worker
#   E2E_MIN_FREE_GB (default 6)  refuse to pull/build below this much free disk
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=env.sh
. "$(dirname "$(readlink -f "$0")")/env.sh"

free_gb="$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
[ "$free_gb" -ge "${E2E_MIN_FREE_GB:-6}" ] || { echo "only ${free_gb}G free on /, need ${E2E_MIN_FREE_GB:-6}G" >&2; exit 2; }

cd "$deploy"
echo "== env (demo mode, site $site)"
[ -f env/gateway.env ] || ./gen-env.py --dummy >/dev/null
set_kv() { # file key value
    if grep -qE "^$2=" "$1"; then sed -i "s|^$2=.*|$2=$3|" "$1"; else echo "$2=$3" >> "$1"; fi
}
set_kv .env SITE_ADDRESS "$site"
set_kv .env TAG "${E2E_TAG:-latest}"
set_kv .env EDGE_SUBNET "$net.0/24"
set_kv .env EDGE_IP_RANGE "$net.128/25"
set_kv .env CADDY_IP "$net.2"
sed -i "s|https://launchpad1.aklamaash.me|$site|g" env/*.env
set_kv env/gateway.env MAX_USER_REQUESTS 100000
set_kv env/gateway.env CORS_ALLOW_ORIGINS "$site"
set_kv env/application.env PLATFORM_BUILD_MAX_PER_USER_PER_HOUR 1000
set_kv env/application.env PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR 1000
set_kv env/application.env DEPLOY_QUOTA_PER_USER_PER_HOUR 1000
set_kv env/application.env DEPLOY_QUOTA_PER_ORG_PER_HOUR 1000
set_kv env/notification.env MAIL_HOST mailsink
set_kv env/infrastructure.env RATE_BUDGET_DATABASES_WRITE_LIMIT 1000
./check-env.sh ./env >/dev/null

echo "== mail sink certificate"
mkdir -p "$state/mail" && chmod 700 "$state" "$state/mail"
[ -s "$state/mail/tls.crt" ] || openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj /CN=mailsink \
    -addext subjectAltName=DNS:mailsink -keyout "$state/mail/tls.key" -out "$state/mail/tls.crt" 2>/dev/null
chmod 644 "$state/mail/tls.crt" "$state/mail/tls.key"

echo "== frontend image from this checkout"
docker build -q --label "$project.owner=$project" -t "$project/frontend:local" \
    --build-arg BASE_REGISTRY=docker.io/library \
    --build-arg NEXT_PUBLIC_API_GATEWAY_URL="$site" \
    --build-arg NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF="${E2E_SCRIPT_REF:-main}" \
    "$repo/launchpad-frontend" >/dev/null

docker build -q --label "$project.owner=$project" -t "$project/runner:local" -f "$repo/e2e/stack/runner.Dockerfile" "$repo/e2e/stack" >/dev/null

echo "== pull backend images at :${E2E_TAG:-latest} (publish.yml tags every main push with its short sha and latest)"
mapfile -t pullable < <($C config --services | grep -vxE 'frontend|runner')
$C pull --quiet "${pullable[@]}"

echo "== datastores and credentials"
$C up -d --wait --wait-timeout 180 postgres mysql mongo redis rabbitmq
$C exec -T postgres bash /opt/launchpad/postgres-roles.sh >/dev/null
$C exec -T rabbitmq sh /opt/launchpad/rabbitmq-init.sh >/dev/null
$C exec -T mongo sh /opt/launchpad/mongo-user.sh >/dev/null

echo "== stack"
$C up -d --remove-orphans --wait --wait-timeout 300
$C exec -T infrastructure-service python manage.py apply_dns_writer_grants >/dev/null
mkdir -p "$state" && chmod 700 "$state"
root=/data/caddy/pki/authorities/local/root.crt
for _ in $(seq 1 60); do $C exec -T caddy test -s "$root" && break; sleep 1; done
$C exec -T caddy cat "$root" > "$state/caddy-root.crt"

echo "== demo seed"
DEMO_SIGNIN_FILE="$state/signin.txt" COMPOSE_FILE="$COMPOSE_FILE" "$deploy/demo/seed-demo.sh" || echo "seed exited non-zero (see above); continuing"

echo "stack ready: $site"
