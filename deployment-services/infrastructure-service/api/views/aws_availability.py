from api.common.envs.application import PLATFORM_AWS_ENV_VARS, app_config
from rest_framework import status
from rest_framework.response import Response
from shared.mode import (
    DEMO_INFRASTRUCTURE_MESSAGE,
    PLATFORM_AWS_NOT_CONFIGURED_MESSAGE,
    is_dev_mode,
    platform_aws_configured,
)

MOCK_SCRIPT_REJECTED_MESSAGE = (
    "This Launchpad deployment does not accept mock-mode script runs. "
    "Re-run the snippet from the dashboard without LAUNCHPAD_MOCK."
)
_MOCK_CALLER_SUFFIX = ":user/mock"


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


def aws_unavailable_response(infra) -> Response | None:
    refused = demo_infrastructure_rejection(infra)
    if refused is not None:
        return refused
    if not platform_aws_configured(PLATFORM_AWS_ENV_VARS):
        return Response(
            {"error": PLATFORM_AWS_NOT_CONFIGURED_MESSAGE, "code": "platform_aws_not_configured"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return None
