#!/usr/bin/env bash
# Seeds the demo organization on a demo-mode stack (DEPLOY_ENV=demo, see RUNBOOK §4d and
# docs/DEMO.md), through Launchpad's own sign-in path and public API:
#   1. seed-user.mjs in auth-service: the demo owner signs in the way a GitHub login does
#   2. seed_demo.py in the gateway container: org "Acme Robotics", one connected infrastructure
#      per cloud the build offers (AWS, GCP, Azure), a database and apps on each, two deploys each
#   3. a sign-in link for the demo owner, written to a root-only file (never printed)
# Idempotent: re-run it to top up after a rehearsal or to get a fresh sign-in link.
#
#   sudo /opt/launchpad/demo/seed-demo.sh            seed
#   sudo /opt/launchpad/demo/seed-demo.sh --purge    delete the seeded infrastructures and apps
#
#   DEMO_SIGNIN_FILE (default /root/launchpad-demo-signin.txt), DEMO_ORG_NAME, DEMO_EMAIL,
#   DEMO_USERNAME, DEMO_GITHUB_ID override the defaults.
set -euo pipefail
here="$(dirname "$(readlink -f "$0")")"
cd "$here/.."
# shellcheck source=../lib.sh
. ./lib.sh

deploy_env="$(grep -E '^DEPLOY_ENV=' .env 2>/dev/null | tail -1 | cut -d= -f2- || true)"
if [ "$deploy_env" != demo ]; then
    echo "refusing: .env DEPLOY_ENV is '${deploy_env:-production}', not demo. Seed only a demo stack (RUNBOOK §4d)." >&2
    exit 2
fi
purge=0
[ "${1:-}" = --purge ] && purge=1

site="$(grep -E '^SITE_ADDRESS=' .env | tail -1 | cut -d= -f2-)"
signin_file="${DEMO_SIGNIN_FILE:-/root/launchpad-demo-signin.txt}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
chmod 700 "$work"

echo "== demo owner sign-in (auth-service)"
cid="$($C ps -q auth-service)"
[ -n "$cid" ] || { echo "auth-service is not running" >&2; exit 1; }
docker cp "$here/seed-user.mjs" "$cid:/app/services/auth-service/demo-seed-user.mjs" >/dev/null
$C exec -T -e DEMO_EMAIL -e DEMO_USERNAME -e DEMO_GITHUB_ID auth-service node demo-seed-user.mjs \
    > "$work/user.out" 2> "$work/user.err" || { echo "seed-user.mjs failed:" >&2; tail -5 "$work/user.err" >&2; exit 1; }
$C exec -T -u root auth-service rm -f demo-seed-user.mjs || true
sed -n 's/^DEMO_TOKENS //p' "$work/user.out" > "$work/tokens.json"
[ -s "$work/tokens.json" ] || { echo "seed-user.mjs printed no tokens" >&2; exit 1; }
echo "ok    demo owner ${DEMO_EMAIL:-maya@acme-robotics.example}"

echo "== seed through the API (gateway)"
# The tokens travel on stdin, ahead of the script, never on a command line.
python3 - "$work/tokens.json" "$purge" "${DEMO_ORG_NAME:-Acme Robotics}" > "$work/preamble.py" <<'PY'
import json, sys
t = json.load(open(sys.argv[1]))
print("import os")
print(f"os.environ['DEMO_ACCESS_TOKEN'] = {json.dumps(t['access_token'])}")
print(f"os.environ['DEMO_REFRESH_TOKEN'] = {json.dumps(t['refresh_token'])}")
print(f"os.environ['DEMO_PURGE'] = {json.dumps(sys.argv[2])}")
print(f"os.environ['DEMO_ORG_NAME'] = {json.dumps(sys.argv[3])}")
PY
rc=0
cat "$work/preamble.py" "$here/seed_demo.py" | $C exec -T gateway python - > "$work/seed.out" 2>&1 || rc=$?
grep -v '^DEMO_SESSION ' "$work/seed.out" || true

if [ "$purge" = 0 ]; then
    session="$(sed -n 's/^DEMO_SESSION //p' "$work/seed.out")"
    if [ -n "$session" ]; then
        umask 077
        python3 -c '
import json, sys, urllib.parse
s = json.loads(sys.argv[1])
q = urllib.parse.urlencode({"access_token": s["access_token"], "refresh_token": s["refresh_token"]})
site = sys.argv[2] if "://" in sys.argv[2] else f"https://{sys.argv[2]}"
print(f"{site.rstrip(chr(47))}/auth/callback#{q}")' "$session" "$site" > "$signin_file"
        echo "sign-in link for the demo owner written to $signin_file (mode 600; one browser session, re-run for another)"
    fi
fi
exit "$rc"
