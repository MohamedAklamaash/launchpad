"""Which builder builds an infrastructure's images, chosen from data: the provider's
`build_service` in shared/cloud_catalog.py, whether the infrastructure's environment carries
that service's build outputs, and the legacy platform-builder flag. No caller names a cloud."""
import re
import uuid

from aws.ecr import ECRClient
from aws.session import gate_mismatch
from django.conf import settings
from shared.cloud_catalog import PROVIDERS, get_provider
from shared.mode import is_dev_mode

from api.build_commands import BuildCommands
from api.builds.buildpacks import check_backend_supports, check_commands_supported
from api.builds.port import (
    BuildBackend,
    BuildError,
    BuildHandle,
    BuildRequest,
    BuildResult,
    LogSource,
    build_timeout_seconds,
)
from api.common.envs.application import app_config
from api.common.naming import app_slug, image_ref

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

NOT_PROVISIONED_MESSAGE = (
    "This infrastructure has no build project in your {label} account yet. Run the "
    "Refresh policy snippet from the infrastructure page; Launchpad then adds the build "
    "project to your account, and builds run there."
)
NO_BUILD_SERVICE_MESSAGE = "Image builds for {label} infrastructures are not available yet."


def _backends() -> dict[str, BuildBackend]:
    from aws.codebuild_builder import CodeBuildBuilder
    from aws.platform_builder import PlatformKanikoBuilder

    from api.builds.brokered import BrokeredBuilder
    from api.builds.k8s_buildkit import InClusterBuildKitBuilder
    from api.builds.simulated import SimulatedBuilder

    backends = {b.id: b for b in (SimulatedBuilder(), CodeBuildBuilder(), PlatformKanikoBuilder(),
                                  InClusterBuildKitBuilder())}
    # Every other build service in the catalog runs in the customer's account through
    # infrastructure-service's broker (Cloud Build, ACR Tasks).
    for provider in PROVIDERS.values():
        if provider.build_service:
            backends.setdefault(provider.build_service, BrokeredBuilder(provider.build_service))
    return backends


def legacy_platform_builder_enabled() -> bool:
    return bool(getattr(settings, "LEGACY_PLATFORM_BUILDER_ENABLED", False))


def _environment_for(infrastructure):
    from api.models.environment import Environment

    environment = Environment.objects.filter(infrastructure_id=infrastructure.id).first()
    if not environment or not environment.ecr_repository_url:
        raise BuildError("Infrastructure has no provisioned container registry")
    return environment


def select_backend(infrastructure, environment) -> BuildBackend:
    backends = _backends()
    if is_dev_mode(app_config.mode):
        return backends["simulated"]
    provider = get_provider(infrastructure.cloud_provider)
    label = provider.label if provider else str(infrastructure.cloud_provider)
    in_account = backends.get(provider.build_service) if provider and provider.build_service else None
    if in_account is not None and (
        not getattr(in_account, "needs_build_outputs", True)
        or (environment.build_project and getattr(environment, "build_source_bucket", None))
    ):
        return in_account
    if legacy_platform_builder_enabled():
        return backends["platform_kaniko"]
    if in_account is not None:
        raise BuildError(NOT_PROVISIONED_MESSAGE.format(label=label))
    raise BuildError(NO_BUILD_SERVICE_MESSAGE.format(label=label))


def backend_for_task(task_ref: str) -> BuildBackend:
    backends = _backends()
    for backend in backends.values():
        if backend.task_prefix and str(task_ref).startswith(backend.task_prefix):
            return backend
    return backends["platform_kaniko"]


def is_simulated_task(task_ref: str) -> bool:
    return backend_for_task(task_ref).id == "simulated"


def start_build(application, infrastructure, sha: str) -> BuildHandle:
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
        raise BuildError("Invalid commit sha: must be exactly 40 lowercase hex characters")
    if gate_mismatch(infrastructure):
        raise ValueError("Cloud access is misconfigured for this infrastructure")

    environment = _environment_for(infrastructure)
    image_tag = f"{app_slug(application.name)}-{sha}"
    request = BuildRequest(
        build_id=uuid.uuid4().hex,
        sha=sha,
        repository_name=ECRClient.repository_name_from_url(environment.ecr_repository_url),
        image_tag=image_tag,
        destination=image_ref(environment.ecr_repository_url, application.name, image_tag),
        build_context=application.build_context or "",
        dockerfile_path=application.dockerfile_path or "Dockerfile",
        build_strategy=application.build_strategy,
        port=application.port,
        commands=BuildCommands.of(application),
    )
    backend = select_backend(infrastructure, environment)
    check_backend_supports(request.build_strategy, backend)
    check_commands_supported(request.commands, backend)
    return backend.start(application, infrastructure, environment, request)


def wait_for_build(handle: BuildHandle, timeout: int | None = None) -> BuildResult:
    timeout = timeout if timeout is not None else build_timeout_seconds()
    return backend_for_task(handle.task_ref).wait(handle, timeout)


def log_source(application, task_ref: str, config) -> LogSource:
    return backend_for_task(task_ref).log_source(application, task_ref, config)
