#!/bin/bash
# Runs promote.sh against stub child scripts (deploy, backup, set-*-mode, seed-demo, smoke, doctor)
# and a stub `docker`, and checks the promotion rules: the backup comes before the purge, the
# purge before the flip, the flip before the deploy; demo -> production refuses to flip while demo
# infrastructures remain; a failed deploy restores the snapshot's env and redeploys the previous
# tag; a doctor warning does not roll anything back; a changed Caddyfile recreates caddy.
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0

mkdir -p "$work/bin"
cat > "$work/bin/docker" <<'STUB'
#!/bin/bash
# compose ps -q postgres -> running; exec infrastructure-service ... -> $STUB_MOCK_ROWS (default 0)
[ "$1" = compose ] || exit 0
shift
echo "docker $*" >> "$STUB_LOG"
case "$*" in
    "ps -q postgres") echo cid ;;
    *infrastructure-service*is_mock*) echo "WARNING 2026-12-11 03:08:08 booting in MODE=dev"; echo "DEMO_INFRASTRUCTURES ${STUB_MOCK_ROWS:-0}" ;;
esac
STUB
chmod +x "$work/bin/docker"

stub() { # name [exit-code-variable]
    printf '#!/bin/bash\necho "%s $* TAG=$(sed -n "s/^TAG=//p" .env 2>/dev/null) MODE=$(sed -n "s/^DEPLOY_ENV=//p" .env 2>/dev/null)" >> "$STUB_LOG"\n%s\n' \
        "$1" "${2:-exit 0}" > "$1"
    chmod +x "$1"
}

run() { # name, from-mode, args...  -> $out $rc $log
    local name="$1" from="$2"; shift 2
    local d="$work/$name"
    mkdir -p "$d/env" "$d/demo" "$d/snap" && cd "$d"
    cp "$src/promote.sh" "$src/lib.sh" .
    printf 'DOCKER_USERNAME=u\nTAG=aaaaaaa\nEDGE_MODE=direct\nDEPLOY_ENV=%s\n' "$from" > .env
    echo "MODE=dev" > env/application.env
    echo "site" > Caddyfile; touch Caddyfile.tunnel; mkdir -p releases
    # caddy was last started with this Caddyfile, unless the case says it changed since
    cat Caddyfile Caddyfile.tunnel | sha256sum | cut -c1-64 > releases/caddy-config.sha256
    stub backup.sh
    stub smoke.sh
    stub doctor.sh 'exit "${STUB_DOCTOR_RC:-0}"'
    # deploy fails for the tag in STUB_FAIL_DEPLOY; the set-*-mode stubs really flip DEPLOY_ENV.
    stub deploy.sh '[ "$1" != "${STUB_FAIL_DEPLOY:-}" ] || exit 1; sed -i "s/^TAG=.*/TAG=$1/" .env'
    stub set-real-mode.sh 'sed -i "s/^DEPLOY_ENV=.*/DEPLOY_ENV=production/" .env; echo "MODE=prod" > env/application.env'
    stub set-demo-mode.sh 'sed -i "s/^DEPLOY_ENV=.*/DEPLOY_ENV=demo/" .env'
    stub demo/seed-demo.sh 'exit "${STUB_SEED_RC:-0}"'
    [ -z "${CHANGE_CADDYFILE:-}" ] || echo "header X-New 1" >> Caddyfile
    rc=0
    out="$(env PATH="$work/bin:$PATH" STUB_LOG="$d/calls.log" LAUNCHPAD_TEST_HOST=1 PROMOTE_BACKUP_ROOT="$d/snap" \
        "${STUB_ENV[@]}" ./promote.sh "$@" 2>&1)" || rc=$?
    log="$(cat "$d/calls.log" 2>/dev/null || true)"
    cd "$work"
}
expect() { local what="$1"; shift; if "$@"; then echo "ok    $what"; else echo "FAIL  $what"; fails=1; fi; }
has() { grep -qF -- "$2" <<<"$1"; }
line_of() { grep -nF -- "$2" <<<"$1" | head -1 | cut -d: -f1; }
before() { local a b; a="$(line_of "$1" "$2")"; b="$(line_of "$1" "$3")"; [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }

STUB_ENV=()
run demo-to-prod demo bbbbbbb --mode production --purge-demo
expect "demo->prod: exit 0" test "$rc" = 0
expect "demo->prod: backup before purge" before "$log" "backup.sh --prepromote" "seed-demo.sh --purge"
expect "demo->prod: purge before flip" before "$log" "seed-demo.sh --purge" "set-real-mode.sh"
expect "demo->prod: gate checked before flip" before "$log" "is_mock" "set-real-mode.sh"
expect "demo->prod: flip before deploy" before "$log" "set-real-mode.sh" "deploy.sh bbbbbbb"
expect "demo->prod: deploys under production" has "$log" "deploy.sh bbbbbbb TAG=aaaaaaa MODE=production"
expect "demo->prod: doctor runs" has "$log" "doctor.sh"
expect "demo->prod: timings printed" has "$out" "== timings"

run no-choice demo bbbbbbb --mode production
expect "demo->prod without a data choice: refused" test "$rc" = 2
expect "demo->prod without a data choice: nothing ran" test -z "$log"

STUB_ENV=(STUB_MOCK_ROWS=3 PROMOTE_GATE_SECONDS=0)
run keep-with-rows demo bbbbbbb --mode production --keep-demo
expect "keep-demo with demo rows: refused" test "$rc" = 1
expect "keep-demo with demo rows: says how many" has "$out" "3 demo infrastructure(s) remain"
expect "keep-demo with demo rows: never flipped or deployed" bash -c '! grep -qE "set-real-mode|deploy.sh" <<<"$0"' "$log"

STUB_ENV=()
run keep-empty demo bbbbbbb --mode production --keep-demo
expect "keep-demo with no demo rows: promotes" test "$rc" = 0

run purge-in-prod production bbbbbbb --mode production --purge-demo
expect "purge in production: refused" test "$rc" = 2

STUB_ENV=(STUB_FAIL_DEPLOY=bbbbbbb)
run deploy-fails demo bbbbbbb --mode production --purge-demo
expect "deploy fails: exit 1" test "$rc" = 1
expect "deploy fails: previous tag redeployed" has "$log" "deploy.sh aaaaaaa"
expect "deploy fails: redeployed in the old mode" has "$log" "deploy.sh aaaaaaa TAG=aaaaaaa MODE=demo"
expect "deploy fails: env restored" bash -c 'grep -q "^DEPLOY_ENV=demo" "$0/.env" && grep -q "MODE=dev" "$0/env/application.env"' "$work/deploy-fails"
expect "deploy fails: says ROLLED BACK" has "$out" "ROLLED BACK"

STUB_ENV=(STUB_DOCTOR_RC=1)
run doctor-warns production bbbbbbb --mode production
expect "doctor warns: release stands (exit 0)" test "$rc" = 0
expect "doctor warns: no rollback" bash -c '! grep -q "deploy.sh aaaaaaa" <<<"$0"' "$log"

STUB_ENV=(CHANGE_CADDYFILE=1)
CHANGE_CADDYFILE=1 run caddy-changed production bbbbbbb --mode production
expect "Caddyfile drift: caddy recreated" has "$log" "up -d --force-recreate --no-deps --wait caddy"
expect "Caddyfile drift: smoke re-run after the recreate" before "$log" "force-recreate" "smoke.sh"
expect "Caddyfile drift: new hash recorded" bash -c 'cmp -s <(cat "$0/Caddyfile" "$0/Caddyfile.tunnel" | sha256sum | cut -c1-64) "$0/releases/caddy-config.sha256"' "$work/caddy-changed"
unset CHANGE_CADDYFILE

STUB_ENV=()
run same-caddy production bbbbbbb --mode production
expect "Caddyfile unchanged: caddy left alone" bash -c '! grep -q "force-recreate" <<<"$0"' "$log"

run to-demo production bbbbbbb --mode demo --seed
expect "prod->demo with seed: exit 0" test "$rc" = 0
expect "prod->demo: flip, deploy, then seed" before "$log" "set-demo-mode.sh" "deploy.sh bbbbbbb"
expect "prod->demo: seed after deploy" before "$log" "deploy.sh bbbbbbb" "seed-demo.sh  TAG"

STUB_ENV=(STUB_SEED_RC=1)
run seed-fails production bbbbbbb --mode demo --seed
expect "seed fails: non-zero exit" test "$rc" = 1
expect "seed fails: release stands (no redeploy of the previous tag)" bash -c '! grep -q "deploy.sh aaaaaaa" <<<"$0"' "$log"
expect "seed fails: says re-run" has "$out" "re-run demo/seed-demo.sh"

exit "$fails"
