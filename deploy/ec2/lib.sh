#!/usr/bin/env bash
EDGE_MODE="${EDGE_MODE:-$(grep -E '^EDGE_MODE=' .env 2>/dev/null | tail -1 | cut -d= -f2- || true)}"
EDGE_MODE="${EDGE_MODE:-direct}"
case "$EDGE_MODE" in
    direct) COMPOSE_FILE=docker-compose.prod.yml ;;
    tunnel) COMPOSE_FILE=docker-compose.prod.yml:docker-compose.tunnel.yml ;;
    *) echo "EDGE_MODE must be direct or tunnel, not '$EDGE_MODE'" >&2; exit 2 ;;
esac
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-$(grep -E '^COMPOSE_PROJECT_NAME=' .env 2>/dev/null | tail -1 | cut -d= -f2- || true)}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-launchpad}"
export EDGE_MODE COMPOSE_FILE COMPOSE_PROJECT_NAME
# shellcheck disable=SC2034  # used by the scripts that source this file
C="docker compose"

take_deploy_lock() {
    [ "${LAUNCHPAD_DEPLOY_LOCK_HELD:-0}" != 1 ] || return 0
    mkdir -p releases
    exec 9>releases/deploy.lock
    flock -n 9 || { echo "another deploy or promote is running (releases/deploy.lock)" >&2; exit 75; }
    export LAUNCHPAD_DEPLOY_LOCK_HELD=1
}
