from shared.mode import (
    DEMO_INFRASTRUCTURE_MESSAGE,
    PLATFORM_AWS_NOT_CONFIGURED_MESSAGE,
    is_production_deploy,
)


class InfrastructureBlockedError(Exception):
    code = "infrastructure_blocked"
    default_message = "This infrastructure does not accept deploys or changes."

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default_message)


class InfrastructureExitedError(InfrastructureBlockedError):
    code = "infrastructure_exited"
    default_message = "This infrastructure has exited and no longer accepts deploys or changes."


class DemoInfrastructureError(InfrastructureBlockedError):
    code = "demo_infrastructure"
    default_message = DEMO_INFRASTRUCTURE_MESSAGE


class PlatformAwsNotConfiguredError(InfrastructureBlockedError):
    code = "platform_aws_not_configured"
    default_message = PLATFORM_AWS_NOT_CONFIGURED_MESSAGE


def require_accepts_changes(infra) -> None:
    from aws.keyless_session import needs_platform_aws_keys
    from shared.mode import platform_aws_configured

    from api.common.envs.application import PLATFORM_AWS_ENV_VARS, PLATFORM_KEYS

    if infra is None:
        return
    if getattr(infra, "exited_at", None) is not None:
        raise InfrastructureExitedError()
    if is_production_deploy() and getattr(infra, "is_mock", False):
        raise DemoInfrastructureError()
    needed = PLATFORM_AWS_ENV_VARS + (PLATFORM_KEYS if needs_platform_aws_keys(infra) else ())
    if not platform_aws_configured(needed):
        raise PlatformAwsNotConfiguredError()
