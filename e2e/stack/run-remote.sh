#!/usr/bin/env bash
# shellcheck disable=SC2029,SC2329  # remote paths expand on the laptop on purpose; teardown runs from the EXIT trap
# Laptop entry point: sync this checkout to the test host, bring up the demo stack, run the
# suite there, and copy the report back. Nothing heavy runs locally.
#   e2e/stack/run-remote.sh [playwright args...]     e.g. -g wizard   or   tests/smoke.spec.ts
#   E2E_HOST (default test@100.125.20.116)   E2E_WORKERS (default 2)
#   E2E_PROJECT, E2E_TAG, E2E_NET: see env.sh (for example E2E_PROJECT=lp-rc E2E_TAG=019d8c2 E2E_NET=90)
#   E2E_KEEP=1 leaves the stack up for another run; otherwise it is torn down at the end.
set -euo pipefail
host="${E2E_HOST:-test@100.125.20.116}"
here="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
project="${E2E_PROJECT:-lp-e2e}"
remote="$project/repo"
fwd="E2E_PROJECT=$project E2E_TAG=${E2E_TAG:-latest} E2E_NET=${E2E_NET:-89} E2E_WORKERS=${E2E_WORKERS:-2} E2E_LOCAL_BACKEND=${E2E_LOCAL_BACKEND:-0}"
ref="$(git -C "$here" rev-parse HEAD)"

ssh "$host" "mkdir -p $remote"
rsync -az --delete \
    --exclude node_modules --exclude .next --exclude .env.local \
    --exclude 'e2e/.state' --exclude 'e2e/test-results' --exclude 'e2e/playwright-report' \
    --exclude 'deploy/ec2/env/*.env' --exclude 'deploy/ec2/.env' \
    --exclude dist --include 'deploy/***' --include 'e2e/***' --include 'launchpad-frontend/***' --include 'identity-services/***' --include 'gateway-service/***' --include 'deployment-services/***' --exclude '*' \
    "$here/" "$host:$remote/"

teardown() { [ "${E2E_KEEP:-0}" = 1 ] || ssh "$host" "$fwd $remote/e2e/stack/down.sh; rm -rf ~/$project"; }
trap teardown EXIT

ssh "$host" "$fwd E2E_SCRIPT_REF=$ref $remote/e2e/stack/up.sh"
rc=0
ssh "$host" "$fwd $remote/e2e/stack/test.sh $(printf '%q ' "$@")" || rc=$?
rsync -az "$host:$remote/e2e/playwright-report" "$host:$remote/e2e/test-results" "$here/e2e/" 2>/dev/null || true
echo "report: $here/e2e/playwright-report/index.html (exit $rc)"
exit "$rc"
