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
set_kv .env DEPLOY_ENV demo
set_kv env/auth.env EMAIL_SIGNUP_ENABLED true
set_kv env/auth.env SIGNUP_MAX_PER_IP_PER_HOUR 1000
set_kv env/auth.env GOOGLE_SIGNIN_ENABLED true
set_kv env/auth.env GOOGLE_CLIENT_ID e2e-google-client
set_kv env/auth.env GOOGLE_DISCOVERY_URL http://fake-google:9099/.well-known/openid-configuration
mkdir -p "$state/google" && chmod 700 "$state" "$state/google"
[ -s "$state/google/client-secret" ] || openssl rand -hex 24 > "$state/google/client-secret"
chmod 644 "$state/google/client-secret"
set_kv env/auth.env GOOGLE_CLIENT_SECRET "$(cat "$state/google/client-secret")"
set_kv env/auth.env GITHUB_CLIENT_ID e2e-github-client
set_kv env/auth.env GITHUB_WEB_URL http://fake-github:9098
set_kv env/auth.env GITHUB_API_URL http://fake-github:9098
mkdir -p "$state/github" && chmod 700 "$state/github"
[ -s "$state/github/client-secret" ] || openssl rand -hex 24 > "$state/github/client-secret"
chmod 644 "$state/github/client-secret"
set_kv env/auth.env GITHUB_CLIENT_SECRET "$(cat "$state/github/client-secret")"
set_kv env/auth.env GITLAB_SIGNIN_ENABLED true
set_kv env/auth.env GITLAB_CLIENT_ID e2e-gitlab-client
set_kv env/auth.env GITLAB_BASE_URL http://fake-gitlab:9097
mkdir -p "$state/gitlab" && chmod 700 "$state/gitlab"
[ -s "$state/gitlab/client-secret" ] || openssl rand -hex 24 > "$state/gitlab/client-secret"
chmod 644 "$state/gitlab/client-secret"
set_kv env/auth.env GITLAB_CLIENT_SECRET "$(cat "$state/gitlab/client-secret")"
set_kv env/auth.env BITBUCKET_SIGNIN_ENABLED true
set_kv env/auth.env BITBUCKET_CLIENT_ID e2e-bitbucket-client
set_kv env/auth.env BITBUCKET_WEB_URL http://fake-bitbucket:9096
set_kv env/auth.env BITBUCKET_API_URL http://fake-bitbucket:9096/2.0
mkdir -p "$state/bitbucket" && chmod 700 "$state/bitbucket"
[ -s "$state/bitbucket/client-secret" ] || openssl rand -hex 24 > "$state/bitbucket/client-secret"
chmod 644 "$state/bitbucket/client-secret"
set_kv env/auth.env BITBUCKET_CLIENT_SECRET "$(cat "$state/bitbucket/client-secret")"
set_kv env/application.env CLOUD_API_ENDPOINT_URL_SOURCE_TEST_HOSTS 1
set_kv env/application.env CLOUD_API_ENDPOINT_URL_BITBUCKET_WEB http://fake-bitbucket:9096
set_kv env/application.env CLOUD_API_ENDPOINT_URL_BITBUCKET_API http://fake-bitbucket:9096/2.0
set_kv env/infrastructure.env GITLAB_SIGNIN_ENABLED true
set_kv env/infrastructure.env BITBUCKET_SIGNIN_ENABLED true
set_kv env/application.env SOURCE_PROVIDERS_ENABLED true
set_kv env/infrastructure.env SOURCE_PROVIDERS_ENABLED true
set_kv env/application.env FIX_PULL_REQUESTS_ENABLED true
set_kv env/infrastructure.env FIX_PULL_REQUESTS_ENABLED true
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

if [ "${E2E_LOCAL_BACKEND:-0}" != 0 ]; then
    echo "== auth-service, notification-service, gateway, application-service and infrastructure-service from this checkout"
    for svc in auth-service notification-service; do
        docker build -q --label "$project.owner=$project" -t "$project/$svc:local" \
            --build-arg BASE_REGISTRY=docker.io/library \
            -f "$repo/identity-services/services/$svc/Dockerfile" "$repo/identity-services" >/dev/null
    done
    docker build -q --label "$project.owner=$project" -t "$project/gateway-service:local" \
        --build-arg BASE_REGISTRY=docker.io/library "$repo/gateway-service" >/dev/null
    for svc in application-service infrastructure-service; do
        docker build -q --label "$project.owner=$project" -t "$project/$svc:local" \
            --build-arg BASE_REGISTRY=docker.io/library \
            -f "$repo/deployment-services/$svc/Dockerfile" "$repo" >/dev/null
    done
    docker build -q --label "$project.owner=$project" -t "$project/application-worker:local" \
        --build-arg BASE_REGISTRY=docker.io/library \
        -f "$repo/deployment-services/application-service/Dockerfile.worker" "$repo" >/dev/null
fi

docker build -q --label "$project.owner=$project" -t "$project/runner:local" -f "$repo/e2e/stack/runner.Dockerfile" "$repo/e2e/stack" >/dev/null

echo "== pull backend images at :${E2E_TAG:-latest} (publish.yml tags every main push with its short sha and latest)"
skip='frontend|runner'
[ "${E2E_LOCAL_BACKEND:-0}" = 0 ] || skip="$skip|auth-service|notification-service|gateway|application-service|application-worker|infrastructure-service"
mapfile -t pullable < <($C config --services | grep -vxE "$skip")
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
