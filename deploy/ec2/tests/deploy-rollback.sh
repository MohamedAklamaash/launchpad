#!/bin/bash
# Runs deploy.sh against a stub `docker` (and stub check-env/backup/smoke) and checks the
# release/rollback rules: a failed pull leaves .env alone and recreates nothing; a release that
# fails after its services were recreated (unhealthy, dns grants, smoke) puts every service
# back on the previous tag; without a previous tag, or with ROLLBACK_ON_FAILURE=0, it stops
# with a clear message instead.
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0

mkdir -p "$work/bin"
cat > "$work/bin/docker" <<'STUB'
#!/bin/bash
# Records "compose <subcommand> TAG=<tag the compose project would use>" and fails on demand.
tag="${TAG:-$(sed -n 's/^TAG=//p' .env)}"
[ "$1" = compose ] || exit 0
shift
echo "$1 TAG=$tag $*" >> "$STUB_LOG"
case "$1" in
    pull) [ "$tag" != "${STUB_FAIL_PULL:-}" ] ;;
    up) case "$*" in *--remove-orphans*) [ "$tag" != "${STUB_FAIL_UP:-}" ] ;; esac ;;
    exec) case "$*" in *apply_dns_writer_grants*) [ "$tag" != "${STUB_FAIL_GRANTS:-}" ] ;; esac ;;
    images) echo '[]' ;;
esac
STUB
chmod +x "$work/bin/docker"

run() { # name, initial TAG, new tag, env assignments...  -> sets $out, $rc, $log, $envtag
    local name="$1" from="$2" to="$3"; shift 3
    local d="$work/$name"
    mkdir -p "$d/init" && cd "$d"
    cp "$src/deploy.sh" "$src/lib.sh" .
    touch Caddyfile Caddyfile.tunnel docker-compose.prod.yml docker-compose.tunnel.yml
    printf 'DOCKER_USERNAME=u\nTAG=%s\nEDGE_MODE=direct\n' "$from" > .env
    printf '#!/bin/sh\nexit 0\n' > check-env.sh
    printf '#!/bin/sh\nexit 0\n' > backup.sh
    # smoke reads the tag the stack is on from .env, as the real one sees the running stack.
    printf '#!/bin/sh\n[ "$(sed -n "s/^TAG=//p" .env)" != "${STUB_FAIL_SMOKE:-}" ]\n' > smoke.sh
    chmod +x check-env.sh backup.sh smoke.sh
    rc=0
    out="$(env PATH="$work/bin:$PATH" STUB_LOG="$d/calls.log" LAUNCHPAD_TEST_HOST=1 "$@" ./deploy.sh "$to" 2>&1)" || rc=$?
    log="$(cat "$d/calls.log" 2>/dev/null || true)"
    envtag="$(sed -n 's/^TAG=//p' .env)"
    cd "$work"
}
expect() { # description, condition...
    local what="$1"; shift
    if "$@"; then echo "ok    $what"; else echo "FAIL  $what"; fails=1; fi
}
has() { grep -qF -- "$2" <<<"$1"; }
ups() { grep -c '^up TAG=.*--remove-orphans' <<<"$log" || true; }

run success aaaaaaa bbbbbbb
expect "success: exit 0" test "$rc" = 0
expect "success: .env on the new tag" test "$envtag" = bbbbbbb
expect "success: one stack up, on the new tag" test "$(grep '^up TAG=.*--remove-orphans' <<<"$log")" != ""
expect "success: pulled with the new tag" has "$log" "pull TAG=bbbbbbb"

run pull-fails aaaaaaa bbbbbbb STUB_FAIL_PULL=bbbbbbb
expect "pull fails: non-zero exit" test "$rc" != 0
expect "pull fails: .env still on the old tag" test "$envtag" = aaaaaaa
expect "pull fails: nothing recreated" test "$(ups)" = 0

for case in up:STUB_FAIL_UP grants:STUB_FAIL_GRANTS smoke:STUB_FAIL_SMOKE; do
    name="${case%%:*}"; var="${case#*:}"
    run "$name-fails" aaaaaaa bbbbbbb "$var=bbbbbbb"
    expect "$name fails: non-zero exit" test "$rc" != 0
    expect "$name fails: .env back on the previous tag" test "$envtag" = aaaaaaa
    expect "$name fails: stack recreated on the new tag, then on the previous one" \
        test "$(grep '^up TAG=.*--remove-orphans' <<<"$log" | cut -d' ' -f2 | tr '\n' ' ')" = "TAG=bbbbbbb TAG=aaaaaaa "
    expect "$name fails: says it rolled back" has "$out" "ROLLED BACK: bbbbbbb failed"
    expect "$name fails: failure recorded" test -f "$work/$name-fails/releases/bbbbbbb.failed"
done

run rollback-also-fails aaaaaaa bbbbbbb STUB_FAIL_SMOKE=bbbbbbb STUB_FAIL_UP=aaaaaaa
expect "rollback fails too: non-zero exit" test "$rc" != 0
expect "rollback fails too: says so" has "$out" "ROLLBACK TO aaaaaaa ALSO FAILED"

run first-install CHANGE_ME_release_sha bbbbbbb STUB_FAIL_SMOKE=bbbbbbb
expect "first install fails: non-zero exit" test "$rc" != 0
expect "first install fails: no rollback attempted" test "$(ups)" = 1
expect "first install fails: says there is nothing to return to" has "$out" "no previous release to return to"

run no-rollback aaaaaaa bbbbbbb STUB_FAIL_SMOKE=bbbbbbb ROLLBACK_ON_FAILURE=0
expect "ROLLBACK_ON_FAILURE=0: non-zero exit" test "$rc" != 0
expect "ROLLBACK_ON_FAILURE=0: stack left on the new tag" test "$envtag" = bbbbbbb
expect "ROLLBACK_ON_FAILURE=0: no second up" test "$(ups)" = 1
expect "ROLLBACK_ON_FAILURE=0: prints the manual rollback" has "$out" "deploy.sh aaaaaaa"

[ "$fails" = 0 ] && echo "deploy rollback rules OK" || { echo "deploy rollback rules FAILED" >&2; exit 1; }
