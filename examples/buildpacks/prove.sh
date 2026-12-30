#!/usr/bin/env bash
# Builds each fixture with the exact pull and `pack build` commands the CodeBuild buildspec
# runs (read from aws/codebuild_buildpacks.py), starts the image and checks that it answers
# on the default port Launchpad bakes in and on an explicit PORT. Needs docker, curl, python3
# and the pack binary from shared/buildpacks.py's PACK_URL (pass its path as PACK_BIN).
# Removes only the lp-bp-* images and containers it created.
#   PACK_BIN=/path/to/pack examples/buildpacks/prove.sh [fixture ...]
# A fixture may carry lp-commands.json ({"install", "build", "start"}): the application's commands, which the
# preflight turns into pack settings and a Procfile the same way a deploy does.
# The static-* fixtures also check that a client-side route falls back to index.html (single-page
# apps) or answers 404 (plain HTML), and take their buildpack settings from the source preflight.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
: "${PACK_BIN:?set PACK_BIN to the pack binary}"
fixtures=("$@")
[ ${#fixtures[@]} -gt 0 ] || fixtures=(node python go)

spec_command() {
    python3 - "$repo" "$1" <<'PY'
import importlib.util, sys
repo, which = sys.argv[1:3]
sys.path.insert(0, f"{repo}/deployment-services")
spec = importlib.util.spec_from_file_location(
    "bp", f"{repo}/deployment-services/application-service/aws/codebuild_buildpacks.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
commands = {"pull": mod.pre_build_commands()[-1],
            "procfile": mod.WRITE_PROCFILE_COMMAND,
            "placeholder": mod.WRITE_PLACEHOLDER_COMMAND,
            "pack": mod.PACK_ENV_ARGS_COMMAND + "; " + mod.PACK_BUILD_COMMAND}
print(commands[which].replace(mod.PACK_BIN, "$PACK_BIN"))
PY
}

pack_env_for() {
    python3 -I - "$repo" "$1" <<'PY'
import os, sys
repo, fixture = sys.argv[1:3]
sys.path.insert(0, f"{repo}/deployment-services/application-service")
sys.path.insert(0, f"{repo}/deployment-services")
import json
from api.build_commands import BuildCommands
from api.builds.preflight import classify, monorepo_hint
tree = sorted(os.path.relpath(os.path.join(d, f), fixture) for d, _, fs in os.walk(fixture) for f in fs)
def read(name):
    with open(os.path.join(fixture, name)) as f:
        return f.read()
settings = json.loads(read("lp-commands.json")) if "lp-commands.json" in tree else {}
commands = BuildCommands(settings.get("install"), settings.get("build"), settings.get("start"))
result = classify([p for p in tree if "/" not in p], read, tree, commands)
if result.kind == "unknown":
    result = monorepo_hint(tree, read) or result
if not result.deployable:
    sys.exit(f"preflight refused {fixture}: {result.refusal()}")
print(" ".join(f"{k}={v}" for k, v in result.pack_env))
print(" ".join(result.buildpack_order))
print(result.procfile)
print(result.placeholder_entry)
print(result.build_context)
PY
}

pull_cmd="$(spec_command pull)"
pack_cmd="$(spec_command pack)"
procfile_cmd="$(spec_command procfile)"
placeholder_cmd="$(spec_command placeholder)"
export PACK_BIN LP_PORT=9191 LP_DETECTED=proof LP_BP_ENV="" LP_BP_ORDER="" LP_PROCFILE="" LP_PLACEHOLDER_ENTRY=""
status=0

eval "$pull_cmd"
for name in "${fixtures[@]}"; do
    image="lp-bp-$name" container="lp-bp-run-$name"
    echo "=== $name"
    export LP_IMAGE="$image"
    { IFS= read -r LP_BP_ENV; IFS= read -r LP_BP_ORDER; IFS= read -r LP_PROCFILE; IFS= read -r LP_PLACEHOLDER_ENTRY; IFS= read -r context; } < <(pack_env_for "$here/$name")
    export LP_BP_ENV LP_BP_ORDER LP_PROCFILE LP_PLACEHOLDER_ENTRY
    echo "  LP_BP_ENV=$LP_BP_ENV LP_BP_ORDER=$LP_BP_ORDER LP_PROCFILE=$LP_PROCFILE LP_PLACEHOLDER_ENTRY=$LP_PLACEHOLDER_ENTRY context=${context:-.}"
    work="$(mktemp -d)"
    cp -r "$here/$name/${context:-.}/." "$work"
    rm -f "$work/lp-commands.json"
    (cd "$work" && eval "$procfile_cmd" && eval "$placeholder_cmd" && eval "$pack_cmd") 2>&1 | grep -E "participating|^paketo-buildpacks/|Successfully built|ERROR|rror:|Failed" || true
    for case in "default:9191:" "explicit:7000:-e PORT=7000"; do
        label="${case%%:*}" rest="${case#*:}" port="${rest%%:*}" extra="${rest#*:}"
        # shellcheck disable=SC2086
        docker run --rm -d --name "$container" $extra -p "127.0.0.1:0:$port" "$image" >/dev/null
        host_port="$(docker port "$container" "$port/tcp" | head -1 | sed 's/.*://')"
        for _ in $(seq 1 20); do curl -s -m 2 -o /dev/null "http://127.0.0.1:$host_port/" && break; sleep 1; done
        if body="$(curl -fsS -m 5 "http://127.0.0.1:$host_port/")"; then
            echo "  $label port $port: ${body:0:120}"
            case "$body" in WRONG*) echo "  $label port $port: the repository's own start script ran instead of the start command"; status=1 ;; esac
        else
            echo "  $label port $port: FAILED"; status=1
        fi
        case "$name" in
        static-*)
            route="$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$host_port/deep/client/route" || true)"
            want=200; [ "$name" = static-html ] && want=404
            echo "  $label port $port: /deep/client/route -> $route (want $want)"
            [ "$route" = "$want" ] || status=1 ;;
        esac
        docker rm -f "$container" >/dev/null
    done
    rm -rf "$work"
    rm -rf "$work"
    docker rmi "$image" >/dev/null
    docker volume ls --quiet --filter "name=pack-cache-library_${image}_" | xargs -r docker volume rm >/dev/null
done
exit $status
