#!/usr/bin/env bash
# Run the suite inside the lp-e2e stack (after up.sh). Extra args go to `playwright test`.
set -euo pipefail
. "$(dirname "$(readlink -f "$0")")/env.sh"
cd "$deploy"
workers="$E2E_WORKERS"
echo "== sessions for $workers worker(s)"
mkdir -p "$state" && chmod 700 "$state"
cid="$($C ps -q auth-service)"
docker cp "$deploy/demo/seed-user.mjs" "$cid:/app/services/auth-service/e2e-seed-user.mjs" >/dev/null
{
    echo '['
    for i in $(seq 1 "$workers"); do
        [ "$i" -gt 1 ] && echo ','
        $C exec -T auth-service node e2e-seed-user.mjs 2>/dev/null | sed -n 's/^DEMO_TOKENS //p'
    done
    echo ']'
} > "$state/raw-sessions.json"
chmod 600 "$state/raw-sessions.json"
$C exec -T -u root auth-service rm -f e2e-seed-user.mjs
$C run --rm runner "$@"
