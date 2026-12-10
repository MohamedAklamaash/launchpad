#!/usr/bin/env bash
# shellcheck disable=SC2029,SC2329  # remote paths expand on the laptop on purpose; teardown runs from the EXIT trap
# Laptop entry point: sync this checkout to the test host, bring up the lp-e2e demo stack, run the
# suite there, and copy the report back. Nothing heavy runs locally.
#   e2e/stack/run-remote.sh [playwright args...]     e.g. -g wizard   or   tests/smoke.spec.ts
#   E2E_HOST (default test@100.125.20.116)   E2E_WORKERS (default 2)
#   E2E_KEEP=1 leaves the stack up for another run; otherwise it is torn down at the end.
set -euo pipefail
host="${E2E_HOST:-test@100.125.20.116}"
here="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
remote="lp-e2e/repo"
ref="$(git -C "$here" rev-parse HEAD)"

ssh "$host" "mkdir -p $remote"
rsync -az --delete \
    --exclude node_modules --exclude .next --exclude .env.local \
    --exclude 'e2e/.state' --exclude 'e2e/test-results' --exclude 'e2e/playwright-report' \
    --exclude 'deploy/ec2/env/*.env' --exclude 'deploy/ec2/.env' \
    --include 'deploy/***' --include 'e2e/***' --include 'launchpad-frontend/***' --exclude '*' \
    "$here/" "$host:$remote/"

teardown() { [ "${E2E_KEEP:-0}" = 1 ] || ssh "$host" "$remote/e2e/stack/down.sh; rm -rf ~/lp-e2e"; }
trap teardown EXIT

ssh "$host" "E2E_WORKERS=${E2E_WORKERS:-2} E2E_SCRIPT_REF=$ref $remote/e2e/stack/up.sh"
rc=0
ssh "$host" "E2E_WORKERS=${E2E_WORKERS:-2} $remote/e2e/stack/test.sh $(printf '%q ' "$@")" || rc=$?
rsync -az "$host:$remote/e2e/playwright-report" "$host:$remote/e2e/test-results" "$here/e2e/" 2>/dev/null || true
echo "report: $here/e2e/playwright-report/index.html (exit $rc)"
exit "$rc"
