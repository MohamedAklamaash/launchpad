#!/usr/bin/env bash
# Builds each fixture with the exact pull and `pack build` commands the CodeBuild buildspec
# runs (read from aws/codebuild_buildpacks.py), starts the image and checks that it answers
# on the default port Launchpad bakes in and on an explicit PORT. Needs docker, curl, python3
# and the pack binary from shared/buildpacks.py's PACK_URL (pass its path as PACK_BIN).
# Removes only the lp-bp-* images and containers it created.
#   PACK_BIN=/path/to/pack examples/buildpacks/prove.sh [fixture ...]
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
commands = {"pull": mod.pre_build_commands()[-1], "pack": mod.build_commands()[3]}
print(commands[which].replace(mod.PACK_BIN, "$PACK_BIN"))
PY
}

pull_cmd="$(spec_command pull)"
pack_cmd="$(spec_command pack)"
export PACK_BIN LP_PORT=9191 LP_DETECTED=proof
status=0

eval "$pull_cmd"
for name in "${fixtures[@]}"; do
    image="lp-bp-$name" container="lp-bp-run-$name"
    echo "=== $name"
    export LP_IMAGE="$image"
    (cd "$here/$name" && eval "$pack_cmd") 2>&1 | grep -E "participating|^paketo-buildpacks/|Successfully built|ERROR" || true
    for case in "default:9191:" "explicit:7000:-e PORT=7000"; do
        label="${case%%:*}" rest="${case#*:}" port="${rest%%:*}" extra="${rest#*:}"
        # shellcheck disable=SC2086
        docker run --rm -d --name "$container" $extra -p "127.0.0.1:0:$port" "$image" >/dev/null
        host_port="$(docker port "$container" "$port/tcp" | head -1 | sed 's/.*://')"
        sleep 3
        if body="$(curl -fsS -m 5 "http://127.0.0.1:$host_port/")"; then
            echo "  $label port $port: $body"
        else
            echo "  $label port $port: FAILED"; status=1
        fi
        docker rm -f "$container" >/dev/null
    done
    docker rmi "$image" >/dev/null
    docker volume ls --quiet --filter "name=pack-cache-library_${image}_" | xargs -r docker volume rm >/dev/null
done
exit $status
