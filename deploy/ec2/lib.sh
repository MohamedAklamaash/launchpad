#!/usr/bin/env bash
# Sourced by deploy.sh, backup.sh and smoke.sh after they cd into /opt/launchpad.
# EDGE_MODE (from the environment or .env): direct (default) = Caddy publishes 80/443 and gets
# its own certificate; tunnel = docker-compose.tunnel.yml overlay, Cloudflare Tunnel, no ports.
EDGE_MODE="${EDGE_MODE:-$(grep -E '^EDGE_MODE=' .env 2>/dev/null | tail -1 | cut -d= -f2- || true)}"
EDGE_MODE="${EDGE_MODE:-direct}"
case "$EDGE_MODE" in
    direct) COMPOSE_FILE=docker-compose.prod.yml ;;
    tunnel) COMPOSE_FILE=docker-compose.prod.yml:docker-compose.tunnel.yml ;;
    *) echo "EDGE_MODE must be direct or tunnel, not '$EDGE_MODE'" >&2; exit 2 ;;
esac
export EDGE_MODE COMPOSE_FILE
# shellcheck disable=SC2034  # used by the scripts that source this file
C="docker compose"
