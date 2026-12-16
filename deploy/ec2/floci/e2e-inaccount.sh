#!/usr/bin/env bash
# End-to-end run of the in-account flow on Floci (a free local AWS emulator), test hosts only:
# onboarding -> provisioning (incl. the CodeBuild builder, source bucket, ECR) -> build from a
# public GitHub repo -> deploy -> URL outputs -> second deploy -> rollback -> delete -> destroy.
# Every step is recorded as PASS, FAIL, GAP (a known emulator gap, docs/LOCAL_AWS_EMULATOR.md)
# or SKIP in $E2E_OUT/results.tsv, and summarized at the end. Exit 1 on any FAIL.
#
#   cd deploy/ec2 && TAG=<published sha> floci/e2e-inaccount.sh
#   E2E_PREFIX (default lp-inacct: compose project <prefix>-app), E2E_KEEP=1 keeps the stack,
#   E2E_REPO / E2E_BRANCH / E2E_CONTEXT / E2E_PORT pick the sample app (default: this repo's
#   examples/hello-launchpad), E2E_OUT (default ./floci-e2e-out).
# Nothing publishes a port except Floci on 127.0.0.1:4566 (see floci/docker-compose.floci.yml).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."

: "${TAG:?set TAG to a published image sha (publish.yml short sha)}"
prefix="${E2E_PREFIX:-lp-inacct}"
out="${E2E_OUT:-$PWD/floci-e2e-out}"
repo_url="${E2E_REPO:-https://github.com/MohamedAklamaash/launchpad}"
branch="${E2E_BRANCH:-main}"
context="${E2E_CONTEXT:-examples/hello-launchpad}"
port="${E2E_PORT:-8080}"
account=222222222222
region=us-east-1
aws_cli="${AWS_CLI_IMAGE:-amazon/aws-cli:2.42.3}"
build_image="$prefix-codebuild:floci"
fwd="$prefix-fwd"
mkdir -p "$out"
results="$out/results.tsv"
: > "$results"
export COMPOSE_PROJECT_NAME="$prefix-app"
C="docker compose -p $COMPOSE_PROJECT_NAME -f docker-compose.prod.yml -f floci/docker-compose.app-overlay.yml"

record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$results"; }
json() {
    python3 -c "import json,sys
try: print(json.loads(sys.stdin.read().strip().splitlines()[-1]).get('$1') or '')
except Exception: print('')"
}
driver() { $C exec -T -e E2E_TOKEN="$token" -e E2E_API=http://localhost:8000/api gateway python - "$@" < floci/e2e_inaccount.py; }
# Environment outputs are not on the public API; read them where the worker saved them.
env_of() {
    $C exec -T infrastructure-service python manage.py shell -c "
import json
from api.models.environment import Environment
e = Environment.objects.filter(infrastructure_id='$1').order_by('-created_at').first()
keys = ('status', 'alb_dns', 'ecr_repository_url', 'build_project', 'build_source_bucket', 'build_log_group',
        'app_domain', 'cdn_distribution_id', 'origin_verify_secret')
print(json.dumps({k: getattr(e, k, None) for k in keys} if e else {}))" 2>/dev/null | tail -1
}
aws_customer() {
    docker run --rm -i --network lpfloci-net -e AWS_ENDPOINT_URL=http://floci:4566 -e AWS_DEFAULT_REGION=$region \
        -e AWS_ACCESS_KEY_ID=$account -e AWS_SECRET_ACCESS_KEY=x -e AWS_PAGER= "$aws_cli" "$@"
}

teardown() {
    [ "${E2E_KEEP:-0}" = 1 ] && { echo "E2E_KEEP=1: stack left up ($COMPOSE_PROJECT_NAME, lpfloci)"; return; }
    $C down -v --remove-orphans >/dev/null 2>&1 || true
    docker rm -f "$fwd" >/dev/null 2>&1 || true
    docker compose -p lpfloci -f floci/docker-compose.floci.yml down -v >/dev/null 2>&1 || true
    docker ps -aq --filter label=lpfloci.owner=lp-floci | xargs -r docker rm -f >/dev/null 2>&1 || true
    docker volume ls -q | grep '^floci-aws-lpfloci' | xargs -r docker volume rm >/dev/null 2>&1 || true
    docker image rm "$build_image" >/dev/null 2>&1 || true
}
summary() {
    echo "== summary ($results)"
    for s in PASS GAP SKIP FAIL; do printf '%s %s\n' "$s" "$(grep -c "	$s	" "$results" || true)"; done
}
trap 'teardown; summary' EXIT
# Anything that stops the run outside a recorded step is a failure too.
trap 'record aborted FAIL "line $LINENO: $BASH_COMMAND"' ERR

free_gb="$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
[ "$free_gb" -ge "${E2E_MIN_FREE_GB:-3}" ] && record preflight PASS "${free_gb}G free" || { record preflight FAIL "only ${free_gb}G free"; exit 1; }

echo "== stack"
docker compose -p lpfloci -f floci/docker-compose.floci.yml up -d --wait >/dev/null
docker build -q -t "$build_image" floci/codebuild-image >/dev/null
python3 gen-env.py --dummy --force >/dev/null
sed -i -e "s|^TAG=.*|TAG=$TAG|" -e "s|^DOCKER_USERNAME=.*|DOCKER_USERNAME=${DOCKER_USERNAME:-mohamedaklamaash}|" .env
grep -q '^COMPOSE_PROJECT_NAME=' .env || echo "COMPOSE_PROJECT_NAME=$COMPOSE_PROJECT_NAME" >> .env
floci/bootstrap-platform.sh ./env >/dev/null
sed -i '/^CODEBUILD_BUILD_IMAGE=/d' env/infrastructure.env && echo "CODEBUILD_BUILD_IMAGE=$build_image" >> env/infrastructure.env
# This lane onboards with external-id trust (bootstrap-platform.sh drops the OIDC settings):
# keyless trust needs an OIDC issuer AWS can fetch over https, which Floci cannot reach here.
record keyless-trust GAP "not exercised: Floci cannot fetch Launchpad's OIDC issuer; external_id trust used"
# publish.yml rebuilds only the services a push changed, so a service may have no image at
# $TAG: run its newest image (:latest) under that tag instead, and say so.
user="${DOCKER_USERNAME:-mohamedaklamaash}"
fallback=""
for svc in gateway-service auth-service application-service application-worker infrastructure-service infrastructure-worker; do
    img="$user/launchpad-$svc"
    docker pull -q "$img:$TAG" >/dev/null 2>&1 && continue
    docker pull -q "$img:latest" >/dev/null && docker tag "$img:latest" "$img:$TAG" && fallback="$fallback $svc"
done
$C up -d --wait postgres redis rabbitmq >/dev/null
$C exec -T postgres bash /opt/launchpad/postgres-roles.sh >/dev/null
$C exec -T rabbitmq sh /opt/launchpad/rabbitmq-init.sh >/dev/null
if $C up -d --wait auth-service gateway application-service application-worker infrastructure-service infrastructure-worker >"$out/up.log" 2>&1; then
    record stack PASS "TAG=$TAG${fallback:+ (:latest for$fallback)}"
else
    record stack FAIL "see $out/up.log"; exit 1
fi
# The onboarding script accepts only https:// or localhost callbacks: a forwarder on both networks.
docker rm -f "$fwd" >/dev/null 2>&1 || true
docker run -d --name "$fwd" --network lpfloci-net alpine/socat:1.8.0.1 TCP-LISTEN:8000,fork,reuseaddr TCP:gateway:8000 >/dev/null
docker network connect "${COMPOSE_PROJECT_NAME}_internal" "$fwd"

echo "== sign-in (auth-service, as a GitHub login would)"
# On a fresh broker, an event published before a consumer binds its queue is dropped: wait for
# every mirror's user and org queues to have a consumer before the sign-in publishes.
for _ in $(seq 1 60); do
    ready="$($C exec -T rabbitmq rabbitmqctl -q list_queues name consumers 2>/dev/null \
        | awk '$1 ~ /^(application|infrastructure)-service\.(auth|org)-events$/ && $2 > 0' | wc -l)"
    [ "$ready" -ge 4 ] && break
    sleep 2
done
# Access tokens live 15 minutes: sign in again (an idempotent upsert) before each long phase.
sign_in() {
    local cid
    cid="$($C ps -q auth-service)"
    docker cp demo/seed-user.mjs "$cid:/app/services/auth-service/e2e-seed-user.mjs" >/dev/null
    token="$($C exec -T -e DEMO_EMAIL=e2e@inaccount.example -e DEMO_USERNAME=e2e-inaccount -e DEMO_GITHUB_ID=97000000077 \
        auth-service node e2e-seed-user.mjs 2>/dev/null | sed -n 's/^DEMO_TOKENS //p' \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')" || return 1
    # seed-user.mjs stores a placeholder GitHub token, which GitHub answers with 401 even for a
    # public repo. Drop it, as for a user who never stored one: the source fetch goes unauthenticated.
    local cleared=0
    for _ in $(seq 1 30); do
        cleared="$($C exec -T application-service python manage.py shell -c "
from api.models.user import User
n = 0
for u in User.objects.filter(email='e2e@inaccount.example'):
    meta = dict(u.metadata or {}); gh = dict(meta.get('github') or {})
    gh.pop('token', None); meta['github'] = gh; u.metadata = meta; u.save(update_fields=['metadata']); n += 1
print(n)" 2>/dev/null | tail -1)"
        [ "${cleared:-0}" -ge 1 ] && return 0
        sleep 2
    done
    return 1
}
sign_in && record sign-in PASS || { record sign-in FAIL; exit 1; }

echo "== onboarding"
infra_json="$(driver create-infra "e2e-inaccount" "$account" "$region" ecs_fargate)" || { record onboarding FAIL "$infra_json"; exit 1; }
infra_id="$(json infra_id <<<"$infra_json")"
if docker run --rm --network "container:$fwd" \
    -e AWS_ENDPOINT_URL=http://floci:4566 -e AWS_ACCESS_KEY_ID=$account -e AWS_SECRET_ACCESS_KEY=x -e AWS_DEFAULT_REGION=$region \
    -e LAUNCHPAD_INFRA_ID="$infra_id" -e LAUNCHPAD_ONBOARDING_TOKEN="$(json onboarding_token <<<"$infra_json")" \
    -e LAUNCHPAD_EXTERNAL_ID="$infra_id" -e LAUNCHPAD_EXPECTED_ACCOUNT_ID=$account -e LAUNCHPAD_COMPUTE_TYPE=ecs_fargate \
    -e LAUNCHPAD_PLATFORM_ACCOUNT_ID="$(json platform_account_id <<<"$infra_json")" \
    -e LAUNCHPAD_PLATFORM_USER="$(json platform_user <<<"$infra_json")" -e LAUNCHPAD_TRUST_MODE=external_id \
    -e LAUNCHPAD_CALLBACK_URL=http://localhost:8000/api/infrastructures/onboarding/callback \
    -v "$PWD/../../app_scripts/create_aws_role.sh:/s.sh:ro" --entrypoint bash "$aws_cli" /s.sh >"$out/onboarding.log" 2>&1; then
    record onboarding PASS "policy v$(json policy_version <<<"$infra_json"), external_id trust"
else
    record onboarding FAIL "see $out/onboarding.log"; exit 1
fi

# Product bug found by this lane (policy v12/v13): AWS has no resource type for
# cloudfront:CreateDistribution, so the distribution/* grant can never allow it; policy v14 moves
# it to "*". Until a v14 image runs here, a test-only shim stands in for that grant.
if aws_customer iam get-policy-version --policy-arn "arn:aws:iam::$account:policy/LaunchpadDeploymentPolicy" \
        --version-id "$(aws_customer iam get-policy --policy-arn "arn:aws:iam::$account:policy/LaunchpadDeploymentPolicy" --query Policy.DefaultVersionId --output text)" \
        --query 'PolicyVersion.Document.Statement[?Resource==`*`].Action[]' --output text | grep -qw cloudfront:CreateDistribution; then
    record cloudfront-create-grant PASS "policy grants CreateDistribution on *"
else
    aws_customer iam put-role-policy --role-name LaunchpadDeploymentRole --policy-name launchpad-floci-shim \
        --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"cloudfront:CreateDistribution","Resource":"*"}]}'
    record cloudfront-create-grant FAIL "product bug: CreateDistribution granted only on distribution/* (fix: policy v14); shim added to continue"
fi

echo "== provisioning"
if prov="$(driver wait-provisioned "$infra_id")"; then
    record provisioning PASS "applied policy v$(json policy_version <<<"$prov")"
else
    record provisioning FAIL "$prov"; exit 1
fi
env_json="$(env_of "$infra_id")"
echo "$env_json" > "$out/environment.json"
project="$(json build_project <<<"$env_json")" bucket="$(json build_source_bucket <<<"$env_json")"
[ -n "$project" ] && [ -n "$bucket" ] && record builder-outputs PASS "$project, $bucket" \
    || record builder-outputs FAIL "environment has no build outputs: $env_json"
aws_customer codebuild batch-get-projects --names "$project" --query 'projects[0].environment.image' --output text \
    >"$out/project.txt" 2>&1 && record codebuild-project PASS "image $(cat "$out/project.txt")" \
    || record codebuild-project FAIL "$(tail -1 "$out/project.txt")"
aws_customer s3api head-bucket --bucket "$bucket" --expected-bucket-owner $account >/dev/null 2>&1 \
    && record source-bucket PASS || record source-bucket FAIL "$bucket"
repo_name="$(json ecr_repository_url <<<"$env_json")"; repo_name="${repo_name##*/}"
aws_customer ecr describe-repositories --repository-names "$repo_name" >/dev/null 2>&1 \
    && record ecr-repository PASS "$repo_name" || record ecr-repository FAIL "$repo_name"

echo "== build + deploy"
sign_in
app_id="$(driver create-app "$infra_id" hello "$repo_url" "$branch" "$context" "$port" | json app_id)"
if d1="$(driver wait-first-deploy "$app_id")"; then
    tag="$(json image_tag <<<"$d1")"
    record build PASS "in-account CodeBuild, image tag $tag, build logs recorded: $(json has_build_logs <<<"$d1")"
    aws_customer ecr describe-images --repository-name "$repo_name" --image-ids imageTag="$tag" >/dev/null 2>&1 \
        && record ecr-image PASS "CodeBuild's role pushed $repo_name:$tag" || record ecr-image FAIL "$repo_name:$tag not in ECR"
    record deploy PASS "$(json deployment_url <<<"$d1")"
    app_path="$(json deployment_url <<<"$d1" | python3 -c 'import sys,urllib.parse; print(urllib.parse.urlparse(sys.stdin.read().strip()).path or "/")')"
else
    record build FAIL "$d1"; record deploy SKIP "no image"
fi
logs="$(driver build-logs "$app_id" || true)"
case "$(json events <<<"$logs")" in
    ''|0) record build-logs GAP "Floci writes no CodeBuild log events (stream exists, empty)" ;;
    *) record build-logs PASS "$(json events <<<"$logs") events" ;;
esac

echo "== URL outputs"
env_json="$(env_of "$infra_id")"
alb="$(json alb_dns <<<"$env_json")"; cdn="$(json app_domain <<<"$env_json")"
# The ALB answers only requests carrying the CDN's origin-verify header (the CDN adds it).
verify="$(json origin_verify_secret <<<"$env_json")"
curl_alb() { docker run --rm --network lpfloci-net curlimages/curl:8.11.1 -s -L -o /dev/null -w '%{http_code}' -H "Host: $alb" "$@" "http://floci:80${app_path:-/}" || true; }
code="$(curl_alb -H "X-Launchpad-Origin-Verify: $verify")"
[ "$code" = 200 ] && record alb-url PASS "$alb -> 200 (with the origin-verify header)" || record alb-url FAIL "$alb -> ${code:-no answer}"
bare="$(curl_alb)"
[ "$bare" != 200 ] && record alb-direct-refused PASS "without the header -> $bare" || record alb-direct-refused FAIL "ALB served a request without the origin-verify header"
if [ -n "$cdn" ]; then record cdn-url GAP "$cdn recorded; *.cloudfront.net does not resolve to Floci"
else record cdn-url FAIL "no CDN domain output"; fi

echo "== second deploy + rollback"
sign_in
if [ -n "${d1:-}" ] && d2="$(driver deploy "$app_id")"; then
    record redeploy PASS "deployment $(json deployments <<<"$d2")"
    if rb="$(driver rollback "$app_id")"; then
        record rollback PASS "to $(json rolled_back_to <<<"$rb")"
    elif grep -q "RepositoryNotFoundException.*/$region/" <<<"$rb"; then
        record rollback GAP "Floci's path-style ECR URI (<acct>/<region>/<repo>) breaks the repo-name parse"
    else
        record rollback FAIL "$rb"
    fi
else
    record redeploy FAIL "${d2:-}"; record rollback SKIP
fi

echo "== delete + destroy"
sign_in
del="$(driver delete-app "$app_id")" && record delete-app PASS || record delete-app FAIL "$del"
if gone="$(driver destroy "$infra_id")"; then
    record destroy PASS "$(json status <<<"$gone")"
elif $C logs --no-log-prefix infrastructure-worker 2>&1 | grep -q "deleting CodeBuild Project.*Project not found"; then
    # Emulator gap: Floci's DeleteProject accepts only the project name; the Terraform provider
    # deletes by ARN. Delete it by name, then destroy again (the refresh drops it from state).
    record destroy GAP "Floci DeleteProject rejects the project ARN the provider sends; deleted by name and retried"
    aws_customer codebuild delete-project --name "$project" >/dev/null 2>&1 || true
    gone="$(driver destroy "$infra_id")" && record destroy-retry PASS "$(json status <<<"$gone")" \
        || record destroy-retry FAIL "$gone"
else
    record destroy FAIL "$gone"
fi
left="$(aws_customer codebuild batch-get-projects --names "$project" --query 'length(projects)' --output text 2>/dev/null || echo '?')"
[ "$left" = 0 ] && record builder-removed PASS || record builder-removed FAIL "codebuild projects left: $left"

! grep -q "	FAIL	" "$results"
