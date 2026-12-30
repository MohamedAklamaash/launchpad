"""The CodeBuild buildspec for a build without a Dockerfile.

Sent per build as `buildspecOverride`, so the customer's build project (and its Terraform) is
untouched: a Dockerfile build keeps the project's own buildspec. The `pack` CLI is downloaded
at a pinned version and checked against a pinned SHA-256 before it runs; the Paketo builder
and run images are pulled by digest. No application environment variable reaches the build:
only the LP_* values below, and pack is given nothing else, so nothing secret can land in the
build log. The build's daemon is new for every build and pack runs with --clear-cache, so no
layer of another app is readable.

Values Launchpad sets per build (StartBuild environment overrides):
  LP_SOURCE_URI   s3:// URI of the source tarball
  LP_CONTEXT_DIR  build context, relative to the unpacked tarball
  LP_IMAGE        full image reference to push (the infrastructure's ECR repository)
  LP_PORT         the app's configured port, baked in as the default PORT
  LP_DETECTED     the languages Launchpad detected, for the build log
  LP_BP_ENV       space-separated KEY=VALUE buildpack settings chosen by the source preflight
                  (api/builds/preflight.py: fixed names and folder names, never repository text)
  LP_BP_ORDER     space-separated buildpack ids that replace the builder's detection order
  LP_PROCFILE     start command written to a Procfile when the repository has none: the generated one
                  (Flask, FastAPI, Django) or the application's own Start command
  LP_PLACEHOLDER_ENTRY  file name of an empty server file created when the Node.js project has no start script and
                  no server file, because the Node.js buildpack only runs a project it can start; the Procfile still
                  starts the app
  LP_WARNINGS     sentences printed to the build log before the build (for example a start script that is
                  not executable)
"""
from shared.buildpacks import (
    BUILDER_IMAGE,
    PACK_SHA256,
    PACK_URL,
    PACK_VERSION,
    RUN_IMAGE,
)

PACK_BIN = "/tmp/lp-pack/pack"
PULL_ATTEMPTS = 4


PACK_ENV_ARGS_COMMAND = (
    'bp_env=(); for kv in ${LP_BP_ENV:-}; do bp_env+=(--env "$kv"); done; '
    'for id in ${LP_BP_ORDER:-}; do bp_env+=(--buildpack "$id"); done'
)
PRINT_WARNINGS_COMMAND = '[ -z "${LP_WARNINGS:-}" ] || echo "[launchpad] warning: $LP_WARNINGS"'
WRITE_PLACEHOLDER_COMMAND = (
    '[ -z "${LP_PLACEHOLDER_ENTRY:-}" ] || [ -e "$LP_PLACEHOLDER_ENTRY" ] || '
    "printf '%s\\n' '// Launchpad placeholder so the Node.js buildpack runs. The Procfile starts the app.' "
    '> "$LP_PLACEHOLDER_ENTRY"'
)
WRITE_PROCFILE_COMMAND = '[ -z "${LP_PROCFILE:-}" ] || printf \'web: %s\\n\' "$LP_PROCFILE" > Procfile'
PACK_BUILD_COMMAND = (
    f'{PACK_BIN} build "$LP_IMAGE" --path . --builder "{BUILDER_IMAGE}" --run-image "{RUN_IMAGE}" '
    '--trust-builder --pull-policy if-not-present --clear-cache --env "BPE_DEFAULT_PORT=$LP_PORT" '
    '${bp_env[@]+"${bp_env[@]}"}'
)


def build_environment(source_uri: str, context_dir: str, image: str, port: int, detected: tuple[str, ...],
                      pack_env: tuple[tuple[str, str], ...] = (), buildpack_order: tuple[str, ...] = (), procfile: str = "",
                      warnings: tuple[str, ...] = (), placeholder_entry: str = "") -> dict:
    return {
        "LP_SOURCE_URI": source_uri,
        "LP_CONTEXT_DIR": context_dir,
        "LP_IMAGE": image,
        "LP_PORT": str(int(port)),
        "LP_DETECTED": ", ".join(detected),
        "LP_BP_ENV": " ".join(f"{key}={value}" for key, value in pack_env),
        "LP_BP_ORDER": " ".join(buildpack_order),
        "LP_PROCFILE": procfile,
        **({"LP_WARNINGS": " ".join(warnings)} if warnings else {}),
        **({"LP_PLACEHOLDER_ENTRY": placeholder_entry} if placeholder_entry else {}),
    }


def _pull_with_retries() -> str:
    return (
        f'for img in "{BUILDER_IMAGE}" "{RUN_IMAGE}"; do ok=0; '
        f"for i in $(seq 1 {PULL_ATTEMPTS}); do "
        'if docker pull --quiet "$img" >/dev/null; then ok=1; break; fi; sleep $((i * 15)); done; '
        '[ "$ok" = 1 ] || { echo "Could not pull $img (see the error above)" >&2; exit 1; }; done'
    )


def pre_build_commands() -> list[str]:
    return [
        "set -euo pipefail",
        ('if ! docker info >/dev/null 2>&1; then (dockerd >/tmp/dockerd.log 2>&1 &); '
         'for i in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 1; done; fi'),
        "mkdir -p /tmp/lp-src /tmp/lp-pack",
        'aws s3 cp --only-show-errors "$LP_SOURCE_URI" /tmp/lp-src.tar.gz',
        "tar -xzf /tmp/lp-src.tar.gz -C /tmp/lp-src --no-same-owner",
        'aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${LP_IMAGE%%/*}"',
        f'curl -fsSL --retry 3 -o /tmp/pack.tgz "{PACK_URL}"',
        f'echo "{PACK_SHA256}  /tmp/pack.tgz" | sha256sum -c -',
        "tar -xzf /tmp/pack.tgz -C /tmp/lp-pack pack",
        f"{PACK_BIN} --version",
        _pull_with_retries(),
    ]


def build_commands() -> list[str]:
    return [
        "set -euo pipefail",
        'cd "/tmp/lp-src/$LP_CONTEXT_DIR"',
        ('echo "[launchpad] No Dockerfile build: using Paketo buildpacks ('
         f'pack {PACK_VERSION}); detected: $LP_DETECTED; default port: $LP_PORT"'),
        PRINT_WARNINGS_COMMAND,
        WRITE_PROCFILE_COMMAND,
        WRITE_PLACEHOLDER_COMMAND,
        PACK_ENV_ARGS_COMMAND,
        PACK_BUILD_COMMAND,
        'docker push "$LP_IMAGE"',
    ]


def post_build_commands() -> list[str]:
    return ["docker volume ls --quiet --filter name=pack-cache | xargs -r docker volume rm >/dev/null 2>&1 || true"]


def _quote(command: str) -> str:
    return "'" + command.replace("'", "''") + "'"


def _phase(name: str, commands: list[str]) -> list[str]:
    return [f"  {name}:", "    commands:", *[f"      - {_quote(c)}" for c in commands]]


def render_buildspec() -> str:
    lines = ["version: 0.2", "env:", "  shell: bash", "phases:"]
    lines += _phase("pre_build", pre_build_commands())
    lines += _phase("build", build_commands())
    lines += _phase("post_build", post_build_commands())
    return "\n".join(lines) + "\n"
