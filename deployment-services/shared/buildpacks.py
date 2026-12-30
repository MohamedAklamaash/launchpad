"""Buildpacks (Cloud Native Buildpacks, Paketo builder): the pinned toolchain, the stacks
Launchpad lists and the build strategies an application can pick.

One module so application-service (build planning), infrastructure-service (`/capabilities`)
and the dashboard read the same list. A stack is listed only after its fixture under
`examples/buildpacks/` was built with exactly these pins and answered over HTTP
(`docs/BUILDPACKS.md`); Paketo's builder detects more than this.

`BUILDPACKS_ENABLED` (off by default) is read by both Django services; nothing here runs
a build.
"""
import os
from dataclasses import dataclass

PACK_VERSION = "0.41.0"
PACK_SHA256 = "bfe7d0d2db7516eb1dd3d17a001746cd11e5ac2263f097ca43987fe32f69ed30"
PACK_URL = (
    f"https://github.com/buildpacks/pack/releases/download/v{PACK_VERSION}/pack-v{PACK_VERSION}-linux.tgz"
)

BUILDER_IMAGE = (
    "paketobuildpacks/builder-jammy-base@sha256:705db5d92e795339918f9b907231da211f92580e8dc41fb96116808d3f20e868"
)
RUN_IMAGE = (
    "paketobuildpacks/run-jammy-base@sha256:f3094b1c5ea2d2e3c7e1fac8d4168d11d3a41fe21d2165fafd89e10da526011a"
)

# Runtime versions the pinned builder can install, read from the buildpack.toml of node-engine 9.1.1 and
# cpython 1.20.2 inside BUILDER_IMAGE. Re-read them whenever BUILDER_IMAGE changes.
NODE_VERSIONS = ("20.20.1", "20.20.2", "22.23.5", "22.24.0", "24.23.0", "24.24.0", "26.15.0", "26.15.1")
PYTHON_VERSIONS = (
    "3.10.21", "3.10.22", "3.11.17", "3.11.18", "3.12.15", "3.12.16",
    "3.13.17", "3.13.18", "3.14.10", "3.14.11", "3.15.2", "3.15.3",
)

STRATEGY_AUTO = "auto"
STRATEGY_DOCKERFILE = "dockerfile"
STRATEGY_BUILDPACKS = "buildpacks"
STRATEGIES = (STRATEGY_AUTO, STRATEGY_DOCKERFILE, STRATEGY_BUILDPACKS)

NO_STACK_MESSAGE = (
    "No supported language found in the repository for a build without a Dockerfile. "
    "Add a Dockerfile, or add one of: {markers}."
)


@dataclass(frozen=True)
class Stack:
    id: str
    label: str
    markers: tuple[str, ...]


SUPPORTED_STACKS = (
    Stack("node", "Node.js", ("package.json",)),
    Stack("python", "Python", ("requirements.txt",)),
    Stack("go", "Go", ("go.mod",)),
    Stack("java", "Java (Maven)", ("pom.xml",)),
    Stack("java-gradle", "Java (Gradle)", ("build.gradle", "build.gradle.kts")),
    Stack("ruby", "Ruby", ("Gemfile",)),
)


def buildpacks_enabled() -> bool:
    return os.environ.get("BUILDPACKS_ENABLED", "").strip().lower() in ("1", "true", "yes")


def stack_labels() -> list[str]:
    return [stack.label for stack in SUPPORTED_STACKS]


def all_markers() -> list[str]:
    return [marker for stack in SUPPORTED_STACKS for marker in stack.markers]


def detect_stacks(root_files) -> list[Stack]:
    present = set(root_files)
    return [stack for stack in SUPPORTED_STACKS if present.intersection(stack.markers)]


def capability() -> dict:
    return {
        "enabled": buildpacks_enabled(),
        "languages": [{"id": stack.id, "label": stack.label} for stack in SUPPORTED_STACKS],
    }
