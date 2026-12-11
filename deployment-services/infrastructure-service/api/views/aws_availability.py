from api.common.envs.application import app_config
from rest_framework import status
from rest_framework.response import Response
from shared.mode import (
    DEMO_INFRASTRUCTURE_MESSAGE,
    PLATFORM_AWS_NOT_CONFIGURED_MESSAGE,
    is_dev_mode,
)

MOCK_SCRIPT_REJECTED_MESSAGE = (
    "This Launchpad deployment does not accept mock-mode script runs. "
    "Re-run the snippet from the dashboard without LAUNCHPAD_MOCK."
)
_MOCK_CALLER_SUFFIX = ":user/mock"
KEYLESS_NOT_CONFIGURED_MESSAGE = (
    "Keyless trust (Launchpad's OIDC issuer) is not configured on this Launchpad deployment, so this "
    "AWS account cannot be reached. Nothing was changed in your account."
)


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes")


def mock_script_rejection(data) -> Response | None:
    if is_dev_mode(app_config.mode):
        return None
    caller_arn = str(data.get("caller_arn") or "")
    if _truthy(data.get("mock")) or caller_arn.endswith(_MOCK_CALLER_SUFFIX):
        return Response(
            {"error": MOCK_SCRIPT_REJECTED_MESSAGE, "code": "mock_script_rejected"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return None


def demo_infrastructure_rejection(infra) -> Response | None:
    if getattr(infra, "is_mock", False) and not is_dev_mode(app_config.mode):
        return Response(
            {"error": DEMO_INFRASTRUCTURE_MESSAGE, "code": "demo_infrastructure"},
            status=status.HTTP_409_CONFLICT,
        )
    return None


def aws_unavailable_response(infra, mode=None) -> Response | None:
    """Refuses when this deployment cannot reach the infrastructure: `mode` (the trust being set up),
    else the stored trust of a connected infrastructure, else any trust this deployment offers."""
    from api.cloud_providers.aws import trust

    refused = demo_infrastructure_rejection(infra)
    if refused is not None:
        return refused
    if mode is None and getattr(infra, "is_cloud_authenticated", False):
        mode = trust.trust_mode(infra)
    modes = (mode,) if mode else trust.TRUST_MODES
    if not any(trust.available(m) for m in modes):
        keyless = modes == (trust.WEB_IDENTITY,)
        return Response(
            {"error": KEYLESS_NOT_CONFIGURED_MESSAGE if keyless else PLATFORM_AWS_NOT_CONFIGURED_MESSAGE,
             "code": "keyless_trust_not_configured" if keyless else "platform_aws_not_configured"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return None
