"""Which way one build runs, Dockerfile or buildpacks, decided from the app's choice, the
platform flag and what the source tarball holds. Provider-neutral: a backend that cannot run
buildpacks says so through `BuildBackend.supports_buildpacks`, not through a cloud name."""
from dataclasses import dataclass

from shared.buildpacks import (
    NO_STACK_MESSAGE,
    STRATEGY_AUTO,
    STRATEGY_BUILDPACKS,
    STRATEGY_DOCKERFILE,
    all_markers,
    buildpacks_enabled,
    detect_stacks,
)

from api.builds.port import BuildError, tarball_file_names

UNAVAILABLE_MESSAGE = (
    "Buildpacks are not available on this target yet. Add a Dockerfile to the repository "
    "or switch the application's build to Dockerfile."
)


def missing_dockerfile_note() -> str:
    """Appended where a backend without buildpacks support finds no Dockerfile."""
    return " Builds without a Dockerfile (buildpacks) are not available on this target yet." if buildpacks_enabled() else ""


@dataclass(frozen=True)
class BuildPlan:
    method: str
    detected: tuple[str, ...] = ()


def effective_strategy(strategy: str | None) -> str:
    """With the platform flag off every build is a Dockerfile build, whatever the app stored."""
    if not buildpacks_enabled():
        return STRATEGY_DOCKERFILE
    return strategy or STRATEGY_AUTO


def check_backend_supports(strategy: str | None, backend) -> None:
    if effective_strategy(strategy) == STRATEGY_BUILDPACKS and not backend.supports_buildpacks:
        raise BuildError(UNAVAILABLE_MESSAGE)


def plan_build(strategy: str | None, tarball_path, context_dir: str, dockerfile: str) -> BuildPlan:
    """`context_dir` and `dockerfile` as in port.context_and_dockerfile. Raises BuildError when
    buildpacks are wanted but no supported language is detected at the context root."""
    chosen = effective_strategy(strategy)
    if chosen == STRATEGY_DOCKERFILE:
        return BuildPlan(STRATEGY_DOCKERFILE)
    names = tarball_file_names(tarball_path)
    if chosen == STRATEGY_AUTO and f"{context_dir}/{dockerfile}" in names:
        return BuildPlan(STRATEGY_DOCKERFILE)
    prefix = f"{context_dir}/"
    root_files = {n[len(prefix):] for n in names if n.startswith(prefix) and "/" not in n[len(prefix):]}
    stacks = detect_stacks(root_files)
    if not stacks:
        raise BuildError(NO_STACK_MESSAGE.format(markers=", ".join(all_markers())))
    return BuildPlan(STRATEGY_BUILDPACKS, tuple(stack.label for stack in stacks))
