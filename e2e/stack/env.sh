# shellcheck shell=bash disable=SC2034  # sourced: the callers use these names
# Sourced by up.sh, test.sh and down.sh: one place for the lp-e2e project's names and addresses.
repo="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)"
deploy="$repo/deploy/ec2"
state="$repo/e2e/.state"
site="https://launchpad.home.arpa"
export COMPOSE_PROJECT_NAME=lp-e2e
export COMPOSE_FILE="docker-compose.prod.yml:$repo/e2e/stack/compose.e2e.yml"
E2E_UID="$(id -u)"
E2E_GID="$(id -g)"
export E2E_REPO="$repo" E2E_UID E2E_GID
export E2E_BROWSER_IP=172.31.89.3 LAUNCHPAD_TEST_HOST=1
export E2E_WORKERS="${E2E_WORKERS:-2}"
C="docker compose"
