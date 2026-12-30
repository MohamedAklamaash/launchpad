"""Which way one build runs, Dockerfile or buildpacks, decided from the app's choice, the
platform flag and what the source tarball holds. Provider-neutral: a backend that cannot run
buildpacks says so through `BuildBackend.supports_buildpacks`, not through a cloud name."""
import tarfile
from dataclasses import dataclass

from shared.buildpacks import (
    STRATEGY_AUTO,
    STRATEGY_BUILDPACKS,
    STRATEGY_DOCKERFILE,
    buildpacks_enabled,
)

from api.build_commands import NO_COMMANDS, BuildCommands
from api.builds.port import BuildError, tarball_file_names
from api.builds.preflight import classify, missing_dockerfile, monorepo_hint
from api.builds.preflight_result import KIND_UNKNOWN, Preflight, refuse

UNAVAILABLE_MESSAGE = (
    "Buildpacks are not available on this target yet. Add a Dockerfile to the repository "
    "or switch the application's build to Dockerfile."
)


def missing_dockerfile_note() -> str:
    """Appended where a backend without buildpacks support finds no Dockerfile."""
    return " Builds without a Dockerfile (buildpacks) are not available on this target yet." if buildpacks_enabled() else ""


MISSING_DOCKERFILE_FIX = "Add the Dockerfile to the repository, or fix the Dockerfile path in the application's settings."


@dataclass(frozen=True)
class BuildPlan:
    method: str
    detected: tuple[str, ...] = ()
    pack_env: tuple[tuple[str, str], ...] = ()
    buildpack_order: tuple[str, ...] = ()
    procfile: str = ""
    warnings: tuple[str, ...] = ()
    placeholder_entry: str = ""


def effective_strategy(strategy: str | None) -> str:
    """With the platform flag off every build is a Dockerfile build, whatever the app stored."""
    if not buildpacks_enabled():
        return STRATEGY_DOCKERFILE
    return strategy or STRATEGY_AUTO


def check_backend_supports(strategy: str | None, backend) -> None:
    if effective_strategy(strategy) == STRATEGY_BUILDPACKS and not backend.supports_buildpacks:
        raise BuildError(UNAVAILABLE_MESSAGE)


UNSUPPORTED_BUILD_STEPS_MESSAGE = (
    "Install and Build commands need builds without a Dockerfile, which are not available on this target yet. "
    "Clear them in the application's Advanced settings, or add a Dockerfile that runs those steps."
)


def check_commands_supported(commands: BuildCommands, backend) -> None:
    if commands.any_build_step and not backend.supports_buildpacks:
        raise BuildError(UNSUPPORTED_BUILD_STEPS_MESSAGE)


MAX_READ_BYTES = 256 * 1024


def _tarball_reader(tarball_path, prefix: str):
    def read(name: str) -> str | None:
        with tarfile.open(tarball_path, "r:gz") as tar:
            try:
                member = tar.getmember(f"{prefix}{name}")
            except KeyError:
                return None
            handle = tar.extractfile(member) if member.isfile() else None
            return handle.read(MAX_READ_BYTES).decode("utf-8", errors="replace") if handle else None

    return read


def _tarball_modes(tarball_path, prefix: str):
    def mode_of(name: str) -> int | None:
        with tarfile.open(tarball_path, "r:gz") as tar:
            try:
                return tar.getmember(f"{prefix}{name}").mode
            except KeyError:
                return None

    return mode_of


DOCKERFILE_BUILD_STEPS_FIX = (
    "Clear the Install command and Build command in the application's Advanced settings, or set Build with to Buildpacks."
)


def plan_build(strategy: str | None, tarball_path, context_dir: str, dockerfile: str,
               commands: BuildCommands = NO_COMMANDS) -> BuildPlan:
    """`context_dir` and `dockerfile` as in port.context_and_dockerfile. Raises BuildError, before
    anything is uploaded or started, when the source cannot be built: the Dockerfile is missing or
    buildpacks are wanted and the tree is not something they can build (api/builds/preflight.py)."""
    chosen = effective_strategy(strategy)
    names = tarball_file_names(tarball_path)
    has_dockerfile = f"{context_dir}/{dockerfile}" in names
    if chosen == STRATEGY_DOCKERFILE or (chosen == STRATEGY_AUTO and has_dockerfile):
        if not has_dockerfile:
            raise BuildError(missing_dockerfile(dockerfile, MISSING_DOCKERFILE_FIX).refusal())
        if commands.any_build_step:
            raise BuildError(f"Install and Build commands do not apply to the Dockerfile build of {dockerfile}. {DOCKERFILE_BUILD_STEPS_FIX}")
        return BuildPlan(STRATEGY_DOCKERFILE)
    prefix = f"{context_dir}/"
    tree = [n[len(prefix):] for n in names if n.startswith(prefix)]
    root_files = [n for n in tree if "/" not in n]
    reader = _tarball_reader(tarball_path, prefix)
    result = classify(root_files, reader, tree, commands, _tarball_modes(tarball_path, prefix))
    if result.kind == KIND_UNKNOWN and "/" not in context_dir:
        result = _subfolder_refusal(tree, reader) or result
    if not result.deployable:
        raise BuildError(result.refusal())
    return BuildPlan(STRATEGY_BUILDPACKS, (result.label,), result.pack_env, result.buildpack_order, result.procfile, result.warnings, result.placeholder_entry)


def _subfolder_refusal(tree: list[str], read) -> Preflight | None:
    found = monorepo_hint(tree, read)
    if found is None:
        return None
    return refuse(found.kind, found.label, found.summary, f"Set the build context to {found.build_context} in the application's settings.")
