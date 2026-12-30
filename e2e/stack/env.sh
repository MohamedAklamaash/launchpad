# shellcheck shell=bash disable=SC2034  # sourced: the callers use these names
# Sourced by up.sh, test.sh and down.sh: one place for the stack's names and addresses.
#   E2E_PROJECT (default lp-e2e)  compose project, image and label prefix
#   E2E_TAG (default latest)      backend image tag, e.g. a release candidate's short sha
#   E2E_COMPOSE_EXTRA             extra compose file layered last, e.g. to run an unmerged service image
#   E2E_LOCAL_BACKEND=1           build auth-service, notification-service, gateway, application-service and infrastructure-service from this checkout (default 0: pull at E2E_TAG)
#                                 (compose.e2e-local-images.yml); 0 pulls them at E2E_TAG like the rest
#   E2E_NET (default 89)          third octet of the private edge subnet 172.31.<n>.0/24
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
