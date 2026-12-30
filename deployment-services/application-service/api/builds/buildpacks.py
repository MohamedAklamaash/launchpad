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

from api.builds.port import BuildError, tarball_file_names
from api.builds.preflight import classify, missing_dockerfile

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


def effective_strategy(strategy: str | None) -> str:
    """With the platform flag off every build is a Dockerfile build, whatever the app stored."""
    if not buildpacks_enabled():
        return STRATEGY_DOCKERFILE
    return strategy or STRATEGY_AUTO


def check_backend_supports(strategy: str | None, backend) -> None:
    if effective_strategy(strategy) == STRATEGY_BUILDPACKS and not backend.supports_buildpacks:
        raise BuildError(UNAVAILABLE_MESSAGE)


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


def plan_build(strategy: str | None, tarball_path, context_dir: str, dockerfile: str) -> BuildPlan:
    """`context_dir` and `dockerfile` as in port.context_and_dockerfile. Raises BuildError, before
    anything is uploaded or started, when the source cannot be built: the Dockerfile is missing or
    buildpacks are wanted and the tree is not something they can build (api/builds/preflight.py)."""
    chosen = effective_strategy(strategy)
    names = tarball_file_names(tarball_path)
    has_dockerfile = f"{context_dir}/{dockerfile}" in names
    if chosen == STRATEGY_DOCKERFILE or (chosen == STRATEGY_AUTO and has_dockerfile):
        if not has_dockerfile:
            raise BuildError(missing_dockerfile(dockerfile, MISSING_DOCKERFILE_FIX).refusal())
        return BuildPlan(STRATEGY_DOCKERFILE)
    prefix = f"{context_dir}/"
    root_files = {n[len(prefix):] for n in names if n.startswith(prefix) and "/" not in n[len(prefix):]}
    result = classify(root_files, _tarball_reader(tarball_path, prefix))
    if not result.deployable:
        raise BuildError(result.refusal())
    return BuildPlan(STRATEGY_BUILDPACKS, (result.label,), result.pack_env, result.buildpack_order)
