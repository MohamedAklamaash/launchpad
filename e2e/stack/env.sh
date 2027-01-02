# shellcheck shell=bash disable=SC2034  # sourced: the callers use these names
repo="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)"
deploy="$repo/deploy/ec2"
state="$repo/e2e/.state"
site="https://launchpad.home.arpa"
project="${E2E_PROJECT:-lp-e2e}"
net="172.31.${E2E_NET:-89}"
export COMPOSE_PROJECT_NAME="$project" E2E_PROJECT="$project"
export COMPOSE_FILE="docker-compose.prod.yml:$repo/e2e/stack/compose.e2e.yml"
[ "${E2E_LOCAL_BACKEND:-0}" = 0 ] || COMPOSE_FILE="$COMPOSE_FILE:$repo/e2e/stack/compose.e2e-local-images.yml"
[ -z "${E2E_COMPOSE_EXTRA:-}" ] || COMPOSE_FILE="$COMPOSE_FILE:$E2E_COMPOSE_EXTRA"
E2E_UID="$(id -u)"
E2E_GID="$(id -g)"
export E2E_REPO="$repo" E2E_UID E2E_GID
export E2E_BROWSER_IP="$net.3" LAUNCHPAD_TEST_HOST=1
export E2E_WORKERS="${E2E_WORKERS:-2}"
C="docker compose"
