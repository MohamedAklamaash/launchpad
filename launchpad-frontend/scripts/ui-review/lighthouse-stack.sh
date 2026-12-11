#!/usr/bin/env bash
# Production-shaped Lighthouse run: `next build` + standalone server + fixture gateway, all behind
# a Caddy rendered from deploy/ec2/Caddyfile (same headers, CSP, compression and caching).
# Needs docker, node 22 and pnpm, and a checkout with deploy/ec2 and launchpad-frontend. Heavy: run
# it on the test host, not a laptop.
#   launchpad-frontend/scripts/ui-review/lighthouse-stack.sh <outDir> [mobile|desktop]...
# Env: ROUTES (comma list), KEEP=1 leaves the stack running, PREFIX names the caddy container.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
FE="$ROOT/launchpad-frontend"
UR="$FE/scripts/ui-review"
OUT=$(realpath -m "$1"); shift
FORMS=("${@:-mobile}")
PREFIX=${PREFIX:-lp-perf}
NEXT_PORT=${NEXT_PORT:-19300} GW_PORT=${GW_PORT:-19381} EDGE_PORT=${EDGE_PORT:-19480}
BASE="http://127.0.0.1:$EDGE_PORT"
ROUTES=${ROUTES:-/,/docs,/security,/login,/pricing,/dashboard,/dashboard/infrastructures,/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0001,/dashboard/applications,/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0001,/dashboard/settings}
mkdir -p "$OUT"

pids=()
cleanup() {
  if [[ ${KEEP:-0} != 1 ]]; then
    kill "${pids[@]}" 2>/dev/null || true
    docker rm -f "$PREFIX-caddy" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

(cd "$FE" && pnpm install --frozen-lockfile --prefer-offline >/dev/null \
  && NEXT_PUBLIC_API_GATEWAY_URL="$BASE" NEXT_TELEMETRY_DISABLED=1 pnpm build | tee "$OUT/build.log" | tail -5)
rm -rf "$FE/.next/standalone/.next/static" "$FE/.next/standalone/public"
cp -r "$FE/.next/static" "$FE/.next/standalone/.next/static"
[[ -d $FE/public ]] && cp -r "$FE/public" "$FE/.next/standalone/public"

(cd "$UR" && { [[ -d node_modules/lighthouse ]] || npm install --no-audit --no-fund >/dev/null; })

PORT=$GW_PORT node "$UR/fixture-gateway.mjs" >"$OUT/gateway.log" 2>&1 & pids+=($!)
PORT=$NEXT_PORT HOSTNAME=127.0.0.1 node "$FE/.next/standalone/server.js" >"$OUT/next.log" 2>&1 & pids+=($!)

sed -e "s#{\$SITE_ADDRESS}#http://127.0.0.1:$EDGE_PORT#" \
    -e "s#gateway:8000#127.0.0.1:$GW_PORT#g" -e "s#frontend:3000#127.0.0.1:$NEXT_PORT#g" \
    -e '/email {\$ACME_EMAIL}/d' "$ROOT/deploy/ec2/Caddyfile" >"$OUT/Caddyfile"
docker rm -f "$PREFIX-caddy" >/dev/null 2>&1 || true
docker run -d --name "$PREFIX-caddy" --label "$PREFIX.owner=$PREFIX" --network host \
  -v "$OUT/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2.8 >/dev/null
for _ in $(seq 60); do curl -fsS -o /dev/null "$BASE/" && break; sleep 1; done
curl -fsS -o /dev/null "$BASE/api/organizations" -H 'Authorization: Bearer x' || true

eval "$(node "$UR/make-token.mjs" | grep -E '^(ACCESS|REFRESH)_TOKEN=' | sed 's/^/export /')"
curl -sS -D "$OUT/headers.txt" -o /dev/null "$BASE/"
for form in "${FORMS[@]}"; do
  (cd "$UR" && BASE=$BASE ACCESS=$ACCESS_TOKEN REFRESH=$REFRESH_TOKEN FORM=$form node lighthouse.mjs "$OUT" "$ROUTES")
done
