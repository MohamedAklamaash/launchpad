#!/usr/bin/env bash
set -euo pipefail

usage() { echo "usage: promote.sh <sha> --mode production|demo [--purge-demo|--keep-demo] [--seed]" >&2; exit 2; }
TAG_NEW="${1:-}"; [ -n "$TAG_NEW" ] && [ "${TAG_NEW#-}" = "$TAG_NEW" ] || usage
shift
target="" data="" seed=0
while [ $# -gt 0 ]; do
    case "$1" in
        --mode) target="${2:-}"; shift ;;
        --purge-demo) data=purge ;;
        --keep-demo) data=keep ;;
        --seed) seed=1 ;;
        *) usage ;;
    esac
    shift
done
case "$target" in production|demo) ;; *) usage ;; esac

cd "$(dirname "$(readlink -f "$0")")"
# shellcheck source=lib.sh
. ./lib.sh

declare -a timings=()
phase_start=0
phase() { phase_start=$SECONDS; current_phase="$1"; echo "== $1"; }
phase_done() { timings+=("$(printf '%-12s %4ss' "$current_phase" $((SECONDS - phase_start)))"); }
summary() { echo "== timings"; printf '   %s\n' "${timings[@]}"; echo "   total        ${SECONDS}s"; }

phase preflight
take_deploy_lock
if [ "${LAUNCHPAD_TEST_HOST:-0}" != 1 ]; then
    [[ "$TAG_NEW" =~ ^[0-9a-f]{7,40}$ ]] || { echo "tag must be a git sha, not '$TAG_NEW'" >&2; exit 2; }
    [ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }
    [ "$target" = production ] || { echo "--mode demo needs LAUNCHPAD_TEST_HOST=1 (a declared test host)" >&2; exit 2; }
fi
env_value() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }
prev="$(env_value TAG)"
current="$(env_value DEPLOY_ENV)"; current="${current:-production}"
[ "$seed" = 0 ] || [ "$target" = demo ] || { echo "--seed is for --mode demo only" >&2; exit 2; }
if [ "$current" = demo ] && [ "$target" = production ] && [ -z "$data" ]; then
    echo "demo -> production: choose --purge-demo (delete the demo data first) or --keep-demo (refused while demo infrastructures exist)" >&2
    exit 2
fi
if [ "$current" = production ] && [ "$data" = purge ]; then
    echo "--purge-demo needs a stack in demo mode; this one is in production" >&2
    exit 2
fi
case "$prev" in CHANGE_ME*|latest|"$TAG_NEW"|"") prev_ok=0 ;; *) prev_ok=1 ;; esac
echo "release $prev -> $TAG_NEW, mode $current -> $target, demo data: ${data:-keep}, seed: $seed"
phase_done

phase snapshot
umask 077
snapshot_root="${PROMOTE_BACKUP_ROOT:-${BACKUP_ROOT:-/root}}"
mkdir -p "$snapshot_root"
snap="$(mktemp -d "$snapshot_root/launchpad-promote-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
cp -p .env "$snap/.env"
cp -Rp env "$snap/env"
cp -p Caddyfile Caddyfile.tunnel "$snap/" 2>/dev/null || true
printf '%s\n%s\n' "$prev" "$current" > "$snap/FROM"
echo "snapshot: $snap"
umask 022
phase_done

phase backup
if [ -n "$($C ps -q postgres 2>/dev/null)" ]; then
    ./backup.sh --prepromote
else
    echo "no running postgres (first install): nothing to back up"
fi
phase_done

demo_infrastructures() {
    $C exec -T infrastructure-service python manage.py shell -c \
        "from api.models.infrastructure import Infrastructure as I; print('DEMO_INFRASTRUCTURES', I.objects.filter(is_mock=True).count())" \
        2>/dev/null | sed -n 's/^DEMO_INFRASTRUCTURES \([0-9][0-9]*\)\r*$/\1/p' | tail -1
}

phase demo-data
if [ "$data" = purge ]; then
    demo/seed-demo.sh --purge
fi
if [ "$target" = production ] && [ "$current" = demo ]; then
    deadline=$((SECONDS + ${PROMOTE_GATE_SECONDS:-120}))
    left="$(demo_infrastructures)"
    while [ "${left:-x}" != 0 ] && [ "$SECONDS" -lt "$deadline" ]; do sleep 5; left="$(demo_infrastructures)"; done
    if [ "${left:-x}" != 0 ]; then
        echo "refusing to flip to production: ${left:-an unknown number of} demo infrastructure(s) remain." >&2
        echo "They would be stuck rows in production (409 demo_infrastructure). Delete them in the dashboard" >&2
        echo "(or re-run with --purge-demo for the seeded ones) and promote again. Nothing was flipped." >&2
        exit 1
    fi
    echo "ok    no demo infrastructures left"
fi
phase_done

rollback() {
    local reason="$1"
    echo "!! promotion to $TAG_NEW ($target) FAILED: $reason" >&2
    if [ "${ROLLBACK_ON_FAILURE:-1}" != 1 ]; then
        echo "!! ROLLBACK_ON_FAILURE=0: left as it is. Snapshot: $snap" >&2
        summary; exit 1
    fi
    echo "!! restoring .env, env/ and the Caddyfiles from $snap" >&2
    cp -p "$snap/.env" .env
    cp -p "$snap/env/"*.env env/
    cp -p "$snap/"Caddyfile* . 2>/dev/null || true
    if [ "$prev_ok" != 1 ]; then
        echo "!! no previous release to deploy (TAG was '${prev:-none}'); env restored, stack left as it is" >&2
        summary; exit 1
    fi
    if ROLLBACK_ON_FAILURE=0 ./deploy.sh "$prev" && $C up -d --force-recreate --no-deps --wait caddy >/dev/null; then
        mkdir -p releases && cat Caddyfile Caddyfile.tunnel 2>/dev/null | sha256sum | cut -c1-64 > releases/caddy-config.sha256
        echo "!! ROLLED BACK: running $prev in $current mode again; deploy.sh's smoke passed. Purged demo data stays purged (restore the prepromote dump to get it back)." >&2
    else
        echo "!! ROLLBACK TO $prev ALSO FAILED: see \`$C ps\`, then RUNBOOK §6b (restore the newest *-prepromote backup)." >&2
    fi
    summary; exit 1
}

phase mode
if [ "$target" != "$current" ]; then
    if [ "$target" = production ]; then
        BACKUP_ROOT="$snapshot_root" ./set-real-mode.sh . || rollback "set-real-mode.sh failed"
    else
        BACKUP_ROOT="$snapshot_root" LAUNCHPAD_TEST_HOST=1 ./set-demo-mode.sh . || rollback "set-demo-mode.sh failed"
    fi
else
    echo "mode stays $current"
fi
phase_done

phase deploy
ROLLBACK_ON_FAILURE=0 ./deploy.sh "$TAG_NEW" || rollback "deploy.sh $TAG_NEW failed"
phase_done

phase edge
caddy_hash() { cat Caddyfile Caddyfile.tunnel 2>/dev/null | sha256sum | cut -c1-64; }
if [ "$(caddy_hash)" != "$(cat releases/caddy-config.sha256 2>/dev/null || true)" ]; then
    echo "Caddyfile differs from the one caddy was started with: recreating caddy"
    $C up -d --force-recreate --no-deps --wait caddy || rollback "caddy did not come back with the new Caddyfile"
    ./smoke.sh || rollback "smoke failed after recreating caddy"
    caddy_hash > releases/caddy-config.sha256
else
    echo "Caddyfile unchanged since caddy last started"
fi
phase_done

seed_failed=0
phase seed
if [ "$seed" = 1 ]; then
    demo/seed-demo.sh || { seed_failed=1; echo "!! demo seed failed (above). The release stands; fix the cause and re-run demo/seed-demo.sh." >&2; }
else
    echo "no seed requested"
fi
phase_done

phase doctor
if ./doctor.sh; then
    echo "doctor: all OK"
else
    echo "doctor reported warnings (above). The release stands; fix or accept them (docs/RELEASE_GO_NO_GO.md)."
fi
phase_done

echo "promoted: $TAG_NEW in $target mode (was $prev in $current mode). Snapshot: $snap"
summary
exit "$seed_failed"
