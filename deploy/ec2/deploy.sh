#!/usr/bin/env bash
# Release the stack at a given image tag. Idempotent: re-running the same tag is a no-op
# pull and a no-op migrate. Rollback is `deploy.sh <previous-tag>`.
#
#   sudo /opt/launchpad/deploy.sh <release-sha>
#
# Layout on the host: /opt/launchpad/{docker-compose.prod.yml,Caddyfile,init/,env/,.env,
# deploy.sh,backup.sh,smoke.sh,check-env.sh,releases/}
set -euo pipefail

TAG_NEW="${1:?usage: deploy.sh <release-sha>}"
[[ "$TAG_NEW" =~ ^[0-9a-f]{7,40}$ ]] || { echo "tag must be a git sha, not '$TAG_NEW'" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }

cd "$(dirname "$(readlink -f "$0")")"
C="docker compose -f docker-compose.prod.yml"
mkdir -p releases

echo "== 1/7 config checks"
./check-env.sh ./env
$C config -q

echo "== 2/7 pre-deploy backup"
./backup.sh --predeploy

echo "== 3/7 pin tag $TAG_NEW and pull"
prev="$(grep -E '^TAG=' .env | cut -d= -f2- || true)"
sed -i "s|^TAG=.*|TAG=$TAG_NEW|" .env
$C pull --quiet

if [ "${VERIFY_ATTESTATION:-0}" = 1 ]; then
    command -v gh >/dev/null || { echo "VERIFY_ATTESTATION=1 needs the gh CLI" >&2; exit 2; }
    user="$(grep -E '^DOCKER_USERNAME=' .env | cut -d= -f2-)"
    for svc in gateway-service auth-service user-service notification-service payment-service \
               application-service application-worker infrastructure-service infrastructure-worker frontend; do
        gh attestation verify "oci://docker.io/$user/launchpad-$svc:$TAG_NEW" --owner "${GITHUB_OWNER:?set GITHUB_OWNER}" >/dev/null
    done
fi

echo "== 4/7 datastores and per-service credentials"
$C up -d --wait --wait-timeout 180 postgres mysql mongo redis rabbitmq
$C exec -T postgres bash /opt/launchpad/postgres-roles.sh
$C exec -T rabbitmq sh /opt/launchpad/rabbitmq-init.sh

echo "== 5/7 bring up the stack (migrations run as one-shots first)"
if ! $C up -d --remove-orphans --wait --wait-timeout 300; then
    echo "stack did not become healthy; previous tag was '${prev:-none}'. Not rolling back automatically." >&2
    $C ps >&2
    exit 1
fi

echo "== 6/7 dns_writer grants"
$C exec -T infrastructure-service python manage.py apply_dns_writer_grants

echo "== 7/7 smoke tests"
./smoke.sh

$C images --format json > "releases/$TAG_NEW.json"
echo "released $TAG_NEW (previous: ${prev:-none}); digests in releases/$TAG_NEW.json"
