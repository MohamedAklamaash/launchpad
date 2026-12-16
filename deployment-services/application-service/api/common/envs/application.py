import os
from dataclasses import dataclass

from dotenv import load_dotenv
from shared.mode import normalize_mode, require_platform_aws
from shared.process_role import assert_no_platform_dns_credentials

load_dotenv()

# The legacy platform builder's own values: required only while LEGACY_PLATFORM_BUILDER_ENABLED
# is set. Images build in the customer's account otherwise, so a host needs none of them.
PLATFORM_BUILDER_ENV_VARS = (
    "PLATFORM_BUILDER_SOURCE_BUCKET",
    "PLATFORM_BUILDER_LAUNCHER_ROLE_ARN",
    "PLATFORM_BUILDER_CLUSTER",
    "PLATFORM_BUILDER_TASK_DEFINITION",
    "PLATFORM_BUILDER_SUBNET_IDS",
    "PLATFORM_BUILDER_SECURITY_GROUP_ID",
    "PLATFORM_BUILDER_LOG_GROUP",
)
# The platform IAM user's keys: needed only to AssumeRole into external-id (legacy trust)
# infrastructures. Keyless infrastructures get sessions from infrastructure-service's broker.
PLATFORM_KEYS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")


def legacy_platform_builder_enabled() -> bool:
    return os.environ.get("LEGACY_PLATFORM_BUILDER_ENABLED", "").strip().lower() in ("1", "true", "yes")


def keyless_trust_configured() -> bool:
    """The session-credentials broker is wired, so keyless infrastructures need no platform keys."""
    return bool(os.environ.get("SESSION_BROKER_TOKEN", "").strip())


# What a production host must have at startup.
PLATFORM_AWS_ENV_VARS = (
    (() if keyless_trust_configured() else PLATFORM_KEYS)
    + (PLATFORM_BUILDER_ENV_VARS if legacy_platform_builder_enabled() else ())
)


def require_platform_aws_configured() -> None:
    require_platform_aws(PLATFORM_KEYS)


def require_platform_builder_configured() -> None:
    require_platform_aws(PLATFORM_KEYS + PLATFORM_BUILDER_ENV_VARS)

@dataclass(frozen=True, slots=True)
class ApplicationConfig:
    mode: str
    django_secret: str
    jwt_secret: str
    django_port: int
    internal_api_token: str
    rabbitmq_url: str
    aws_access_key_id: str
    aws_secret_access_key: str
    redis_host: str
    redis_port: int
    redis_password: str
    redis_db: int
    deployment_max_infra_worker: int

    @classmethod
    def from_env(cls) -> "ApplicationConfig":
        assert_no_platform_dns_credentials("application-service")
        return cls(
            mode=normalize_mode(os.environ.get("MODE", "prod")),
            django_secret=os.environ["DJANGO_SECRET"],
            jwt_secret=os.environ["JWT_SECRET"],
            django_port=os.environ["DJANGO_PORT"],
            internal_api_token=os.environ["INTERNAL_API_TOKEN"],
            rabbitmq_url=os.environ["RABBITMQ_URL"],
            # Legacy external_id trust only; absent on a keyless deployment. Empty counts as a
            # placeholder, so require_platform_aws_configured() still refuses AWS work with them.
            aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID", ""),
            aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY", ""),
            redis_host=os.environ["REDIS_HOST"],
            redis_port=os.environ["REDIS_PORT"],
            redis_password=os.environ["REDIS_PASSWORD"],
            redis_db=os.environ["REDIS_DB"],
            deployment_max_infra_worker=os.environ.get("DEPLOYMENT_MAX_INFRA_WORKERS", "10")
        )

app_config = ApplicationConfig.from_env()
