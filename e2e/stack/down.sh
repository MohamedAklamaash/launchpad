#!/usr/bin/env bash
set -uo pipefail
# shellcheck source-path=SCRIPTDIR source=env.sh
. "$(dirname "$(readlink -f "$0")")/env.sh"
cd "$deploy" && $C --profile runner down -v --remove-orphans
docker image rm -f "$project/frontend:local" "$project/runner:local" \
    "$project/auth-service:local" "$project/notification-service:local" "$project/gateway-service:local" \
    "$project/application-service:local" "$project/infrastructure-service:local" >/dev/null 2>&1
docker image prune -f --filter "label=$project.owner=$project" >/dev/null
rm -rf "$state"
