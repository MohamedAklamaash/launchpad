#!/usr/bin/env bash
# Run the suite inside the stack (after up.sh). Extra args go to `playwright test`.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=env.sh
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
docker cp "$repo/e2e/stack/seed-member.mjs" "$cid:/app/services/auth-service/e2e-seed-member.mjs" >/dev/null
{
    echo '['
    first=1
    for role in ${E2E_MEMBER_ROLES:-viewer developer}; do
        [ "$first" = 1 ] || echo ','
        first=0
        $C exec -T -e E2E_ROLE="$role" auth-service node e2e-seed-member.mjs 2>/dev/null | sed -n 's/^E2E_MEMBER //p'
    done
    echo ']'
} > "$state/raw-members.json"
chmod 600 "$state/raw-members.json"
docker cp "$repo/e2e/stack/seed-auth-users.mjs" "$cid:/app/services/auth-service/e2e-seed-auth-users.mjs" >/dev/null
$C exec -T -e E2E_RUN_ID="$(date +%s)" auth-service node e2e-seed-auth-users.mjs 2>/dev/null | sed -n 's/^E2E_AUTH_USERS //p' > "$state/raw-auth-users.json"
chmod 600 "$state/raw-auth-users.json"
$C exec -T -u root auth-service rm -f e2e-seed-user.mjs e2e-seed-member.mjs e2e-seed-auth-users.mjs
$C run --rm runner "$@"
