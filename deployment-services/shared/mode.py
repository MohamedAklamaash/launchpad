import os

DEV_MODE = "dev"
PROD_MODE = "prod"
PRODUCTION_DEPLOY_ENV = "production"
# CLOUD_API_ENDPOINT_URL_<PROVIDER> points a provider adapter at a local emulator (deployment-services/fakecloud).
CLOUD_ENDPOINT_OVERRIDE_PREFIX = "CLOUD_API_ENDPOINT_URL_"

PLATFORM_AWS_NOT_CONFIGURED_MESSAGE = (
    "Platform AWS is not configured on this Launchpad deployment yet, so AWS accounts "
    "cannot be connected and apps cannot be deployed. Nothing was created in your account."
)
DEMO_INFRASTRUCTURE_MESSAGE = (
    "This infrastructure was created in demo mode and never existed in AWS. It cannot be "
    "connected, provisioned or deployed to; delete it and create a new one."
)

_PLACEHOLDER_ACCOUNT_IDS = ("123456789012", "000000000000")

REAL_AWS_CREDENTIAL_ENV_VARS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
    "AWS_ROLE_ARN",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
)

_PLACEHOLDER_CREDENTIAL_VALUES = frozenset(
    {
        "your_aws_access_key",
        "your_aws_secret_key",
        "changeme",
        "placeholder",
        "dev",
        "mock",
        "none",
        "test",
    }
)


class ProductionGuardError(RuntimeError):
    pass


class PlatformAwsNotConfigured(RuntimeError):
    code = "platform_aws_not_configured"

    def __init__(self, message: str = PLATFORM_AWS_NOT_CONFIGURED_MESSAGE):
        super().__init__(message)


def is_production_deploy() -> bool:
    return os.environ.get("DEPLOY_ENV", "").strip().lower() == PRODUCTION_DEPLOY_ENV


def allow_no_platform_aws() -> bool:
    return os.environ.get("ALLOW_NO_PLATFORM_AWS", "").strip().lower() in ("1", "true", "yes")


def normalize_mode(raw) -> str:
    value = (raw or "").strip().lower()
    if value == DEV_MODE and is_production_deploy():
        raise ProductionGuardError(
            "MODE=dev (mocked AWS) is forbidden when DEPLOY_ENV=production. Set MODE=prod."
        )
    return DEV_MODE if value == DEV_MODE else PROD_MODE


def is_dev_mode(mode) -> bool:
    return normalize_mode(mode) == DEV_MODE


def _is_real_credential_value(value: str) -> bool:
    candidate = value.strip()
    if not candidate:
        return False
    return candidate.lower() not in _PLACEHOLDER_CREDENTIAL_VALUES


def detected_real_aws_credentials() -> list[str]:
    return [
        name
        for name in REAL_AWS_CREDENTIAL_ENV_VARS
        if _is_real_credential_value(os.environ.get(name, ""))
    ]


def real_aws_credentials_present() -> bool:
    return bool(detected_real_aws_credentials())


def _is_placeholder_platform_value(value: str) -> bool:
    candidate = value.strip()
    lowered = candidate.lower()
    return (
        not candidate
        or "change_me" in lowered
        or lowered.startswith("test-")
        or lowered in _PLACEHOLDER_CREDENTIAL_VALUES
        or any(account in candidate for account in _PLACEHOLDER_ACCOUNT_IDS)
    )


def placeholder_platform_vars(names) -> list[str]:
    return [name for name in names if _is_placeholder_platform_value(os.environ.get(name, ""))]


def platform_aws_configured(names) -> bool:
    return not (is_production_deploy() and placeholder_platform_vars(names))


def require_platform_aws(names) -> None:
    if not platform_aws_configured(names):
        raise PlatformAwsNotConfigured()


def enforce_production_guards(service_name: str, platform_vars, logger) -> None:
    if not is_production_deploy():
        return
    if os.environ.get("AWS_ENDPOINT_URL", "").strip():
        raise ProductionGuardError(
            f"{service_name}: AWS_ENDPOINT_URL (an AWS emulator) is forbidden when "
            "DEPLOY_ENV=production."
        )
    overrides = sorted(k for k in os.environ if k.startswith(CLOUD_ENDPOINT_OVERRIDE_PREFIX) and os.environ[k].strip())
    if overrides:
        raise ProductionGuardError(
            f"{service_name}: {', '.join(overrides)} (a cloud API emulator) is forbidden when DEPLOY_ENV=production."
        )
    placeholders = placeholder_platform_vars(platform_vars)
    if not placeholders:
        return
    if not allow_no_platform_aws():
        raise ProductionGuardError(
            f"{service_name}: placeholder platform AWS values in production: "
            f"{', '.join(placeholders)}. Set the real values, or set ALLOW_NO_PLATFORM_AWS=1 "
            "to run without platform AWS (AWS features then fail with a clear error)."
        )
    logger.warning(
        "%s: platform AWS is not configured (ALLOW_NO_PLATFORM_AWS=1); onboarding, "
        "provisioning and deploys are refused until it is. Placeholder values: %s",
        service_name,
        ", ".join(placeholders),
    )


def enforce_dev_mode_safety(mode, service_name: str, logger) -> None:
    if not is_dev_mode(mode):
        logger.warning("%s booting in MODE=prod — real AWS path active.", service_name)
        return

    detected = detected_real_aws_credentials()
    if detected:
        logger.warning(
            "%s booting in MODE=dev — AWS calls are MOCKED. Real-looking AWS env vars are "
            "present and will be IGNORED: %s",
            service_name,
            ", ".join(detected),
        )
    else:
        logger.warning("%s booting in MODE=dev — AWS calls are MOCKED.", service_name)
