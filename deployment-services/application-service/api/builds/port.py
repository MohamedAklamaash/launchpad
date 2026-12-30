"""The image-build port: what the deploy pipeline and the build-logs API need from a builder,
and nothing about which cloud runs it. Adapters live beside their cloud's clients
(aws/codebuild_builder.py, aws/platform_builder.py) and register in api/builds/registry.py."""
import re
import tarfile
from dataclasses import dataclass, field

from django.conf import settings

from api.build_commands import NO_COMMANDS, BuildCommands

MOCK_TASK_ID_PREFIX = "mock-task-"
BUILD_UNAVAILABLE_MESSAGE = "Build service is temporarily unavailable"
DEFAULT_BUILD_TIMEOUT_SECONDS = 1800

_DOCKER_HUB_RATE_LIMIT_RE = re.compile(r"toomanyrequests|429 too many requests", re.IGNORECASE)
_FAILURE_ANCHOR_RE = re.compile(
    r"Command did not exit successfully|Phase complete: \w+ State: FAILED|did not complete successfully|could not find app in|ERROR: failed to (build|detect|export)|^err: ",
    re.IGNORECASE,
)
_BUILD_NOISE_RE = re.compile(
    r"^(\[Container\] \S+ \S+ )?(Expanding |Assembling file list|Report auto-discover|"
    r"Phase complete: \w+ State: SUCCEEDED|Phase context status code:\s*Message:\s*$|"
    r"Phase complete: UPLOAD_ARTIFACTS)",
)
FAILURE_LINES_BEFORE = 25
FAILURE_LINES_AFTER = 8
MAX_FAILURE_EXCERPT_CHARS = 3000
_UNSAFE_PATH_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


class BuildError(Exception):
    pass


class BuildLogsUnavailable(BuildError):
    """The builder that ran this build can no longer be read (e.g. the legacy platform builder
    is switched off). The logs API answers 409 rather than failing."""


@dataclass(frozen=True)
class BuildHandle:
    build_id: str
    task_ref: str
    infrastructure: object
    application_id: str
    repository_name: str
    image_tag: str
    sha: str
    destination: str
    is_mock: bool
    state: dict = field(default_factory=dict)


@dataclass(frozen=True)
class BuildResult:
    image_tag: str
    resolved_sha: str
    image_digest: str | None
    method: str = "dockerfile"


@dataclass(frozen=True)
class LogSource:
    """Where one build's log lines live: a CloudWatch-Logs-shaped client, its group, and the
    streams to read as (label, stream name) pairs. The label is the API's `container` field."""
    logs_client: object
    log_group: str
    streams: tuple


class BuildBackend:
    id: str = ""
    # build_task_id values this backend wrote start with it; the registry routes log reads by it.
    task_prefix: str = ""
    # Whether the backend needs the environment's provisioned build outputs (a build project and a
    # source bucket); a builder that runs inside the customer's own cluster needs none.
    needs_build_outputs: bool = True
    # Whether the backend can build a repository that has no Dockerfile (api/builds/buildpacks.py).
    supports_buildpacks: bool = False

    def start(self, application, infrastructure, environment, build) -> BuildHandle:
        raise NotImplementedError

    def wait(self, handle: BuildHandle, timeout: int) -> BuildResult:
        raise NotImplementedError

    def log_source(self, application, task_ref: str, config) -> LogSource:
        raise NotImplementedError


@dataclass(frozen=True)
class BuildRequest:
    """One build, as every backend sees it: the commit, the tag and full image reference to push,
    and the app's own monorepo settings."""
    build_id: str
    sha: str
    repository_name: str
    image_tag: str
    destination: str
    build_context: str
    dockerfile_path: str
    build_strategy: str = "auto"
    port: int = 8080
    commands: BuildCommands = NO_COMMANDS


def build_timeout_seconds() -> int:
    return int(getattr(settings, "BUILD_TIMEOUT_SECONDS", DEFAULT_BUILD_TIMEOUT_SECONDS))


def _clean_relative_path(value: str | None, what: str) -> str:
    cleaned = (value or "").strip().strip("/")
    if _UNSAFE_PATH_CHARS_RE.search(cleaned) or ".." in cleaned.split("/"):
        raise BuildError(f"{what} must be a plain relative path inside the repository")
    return cleaned


def context_and_dockerfile(top_dir: str, build_context: str | None, dockerfile_path: str | None) -> tuple[str, str]:
    """The build context directory (relative to the unpacked tarball) and the Dockerfile path
    relative to that context. A Dockerfile named with the context prefix is made relative."""
    build_context = _clean_relative_path(build_context, "build_context")
    dockerfile_path = _clean_relative_path(dockerfile_path, "dockerfile_path") or "Dockerfile"

    context_dir = f"{top_dir}/{build_context}" if build_context else top_dir
    if not build_context:
        return context_dir, dockerfile_path
    if dockerfile_path == build_context:
        raise BuildError("dockerfile_path must name a file, not the build context directory")
    if dockerfile_path.startswith(f"{build_context}/"):
        return context_dir, dockerfile_path[len(build_context) + 1:]
    return context_dir, dockerfile_path


def tarball_top_dir(tarball_path) -> str:
    with tarfile.open(tarball_path, "r:gz") as tar:
        names = tar.getnames()
    if not names:
        raise BuildError("Fetched source tarball is empty")
    top_dir = names[0].split("/", 1)[0]
    if not top_dir or top_dir in (".", ".."):
        raise BuildError("Fetched source tarball has no identifiable top-level directory")
    return top_dir


def tarball_file_names(tarball_path) -> list[str]:
    with tarfile.open(tarball_path, "r:gz") as tar:
        return [m.name for m in tar.getmembers() if m.isfile()]


DOCKER_HUB_RATE_LIMIT_BUILDPACKS_MESSAGE = (
    "Docker Hub rate limit exceeded while pulling the buildpacks builder image. "
    "Docker Hub limits anonymous pulls per IP address and CodeBuild shares addresses; "
    "wait a few minutes and deploy again, or add a Dockerfile that uses ECR Public Gallery images."
)


def summarize_build_failure(log_tail: str | None, buildpacks: bool = False) -> str | None:
    if not log_tail:
        return None
    if _DOCKER_HUB_RATE_LIMIT_RE.search(log_tail):
        if buildpacks:
            return DOCKER_HUB_RATE_LIMIT_BUILDPACKS_MESSAGE
        return (
            "Docker Hub rate limit exceeded. "
            "Update your Dockerfile to use ECR Public Gallery images "
            "(e.g. public.ecr.aws/docker/library/python:3.11-slim)."
        )
    from api.services.build_logs_service import _sanitize_message

    lines = [_sanitize_message(line) for line in log_tail.splitlines() if line.strip()]
    lines = [line for line in lines if not _BUILD_NOISE_RE.match(line.strip())]
    anchor = next((i for i, line in enumerate(lines) if _FAILURE_ANCHOR_RE.search(line)), None)
    if anchor is None:
        window = lines[-FAILURE_LINES_BEFORE:]
    else:
        window = lines[max(0, anchor - FAILURE_LINES_BEFORE):anchor + FAILURE_LINES_AFTER + 1]
    return "\n".join(window)[-MAX_FAILURE_EXCERPT_CHARS:] or None
