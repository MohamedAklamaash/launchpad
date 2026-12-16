import logging

from api.cloud_providers.aws import trust
from api.common.envs.application import app_config
from api.mock.aws_fixtures import synthesize_assumed_role_metadata
from api.models.infrastructure import Infrastructure
from botocore.exceptions import ClientError
from shared.enums.cloud_provider import CloudProvider
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE, is_dev_mode

logger = logging.getLogger(__name__)

CREDENTIAL_KEYS = ("aws_access_key_id", "aws_secret_access_key", "aws_session_token")

SESSION_DURATION_SECONDS = 7200
FALLBACK_SESSION_DURATION_SECONDS = 3600


def _authenticate_mock_infrastructure(infrastructure: Infrastructure, mode=None) -> dict:
    synthesized = synthesize_assumed_role_metadata(infrastructure)
    metadata = infrastructure.metadata or {}
    infrastructure.metadata = {
        **{k: v for k, v in metadata.items() if k not in CREDENTIAL_KEYS},
        **{k: v for k, v in synthesized.items() if k not in CREDENTIAL_KEYS},
    }
    infrastructure.is_cloud_authenticated = True
    fields = ["metadata", "is_cloud_authenticated", "updated_at"]
    if mode is not None:
        infrastructure.provider_identity = trust.with_trust_mode(infrastructure.provider_identity, mode)
        fields.append("provider_identity")
    infrastructure.save(update_fields=fields)
    logger.warning(
        "MOCK AssumeRole synthesized in dev mode",
        extra={"infra_id": str(infrastructure.id), "is_mock": True},
    )
    return {k: synthesized[k] for k in CREDENTIAL_KEYS}


def _assume(infrastructure: Infrastructure, duration_seconds: int, mode=None):
    return trust.assume(infrastructure, duration_seconds, mode=mode)


def _assume_role_with_fallback(infrastructure: Infrastructure, mode=None) -> dict:
    duration = SESSION_DURATION_SECONDS if infrastructure.compute_type == "eks" else FALLBACK_SESSION_DURATION_SECONDS
    try:
        response = _assume(infrastructure, duration, mode)
    except ClientError as e:
        if duration == FALLBACK_SESSION_DURATION_SECONDS or e.response.get("Error", {}).get("Code") != "ValidationError":
            raise
        logger.warning(
            "AssumeRole rejected DurationSeconds=%s for infra %s (%s); retrying with %s",
            SESSION_DURATION_SECONDS,
            infrastructure.id,
            type(e).__name__,
            FALLBACK_SESSION_DURATION_SECONDS,
        )
        response = _assume(infrastructure, FALLBACK_SESSION_DURATION_SECONDS, mode)

    creds = response["Credentials"]
    return {
        "aws_access_key_id": creds["AccessKeyId"],
        "aws_secret_access_key": creds["SecretAccessKey"],
        "aws_session_token": creds["SessionToken"],
    }


def authenticate_infrastructure(infrastructure: Infrastructure, mode=None) -> dict:
    """Assume the infrastructure's role in `mode` (default: its stored trust mode) and mark it
    authenticated. Onboarding and the trust-mode migration pass the mode being proven."""
    if infrastructure.cloud_provider != CloudProvider.AWS:
        raise ValueError("Invalid cloud provider")

    if not infrastructure.code:
        raise ValueError("AWS Account ID is required in the infrastructure code field")

    dev_mode = is_dev_mode(app_config.mode)
    if infrastructure.is_mock and not dev_mode:
        raise ValueError(DEMO_INFRASTRUCTURE_MESSAGE)
    if dev_mode and not infrastructure.is_mock:
        raise ValueError("Refusing mock AssumeRole against a real infrastructure")

    if infrastructure.is_mock:
        return _authenticate_mock_infrastructure(infrastructure, mode)

    metadata = infrastructure.metadata or {}

    try:
        credentials = _assume_role_with_fallback(infrastructure, mode)
        infrastructure.is_cloud_authenticated = True
        fields = ["is_cloud_authenticated", "updated_at"]
        if mode is not None:
            # The trust mode just proven is saved with the authentication itself, never apart from it.
            infrastructure.provider_identity = trust.with_trust_mode(infrastructure.provider_identity, mode)
            fields.append("provider_identity")
        infrastructure.save(update_fields=fields)
        return credentials

    except Exception:
        logger.exception(
            "AssumeRole failed for infra %s", infrastructure.id
        )
        infrastructure.is_cloud_authenticated = False
        infrastructure.metadata = {**metadata, "error": "AssumeRole failed"}
        infrastructure.save(update_fields=["metadata", "is_cloud_authenticated", "updated_at"])
        raise


def assume_role_credentials_only(infrastructure: Infrastructure, mode=None) -> dict:
    if infrastructure.cloud_provider != CloudProvider.AWS:
        raise ValueError("Invalid cloud provider")

    if not infrastructure.code:
        raise ValueError("AWS Account ID is required in the infrastructure code field")

    dev_mode = is_dev_mode(app_config.mode)
    if infrastructure.is_mock and not dev_mode:
        raise ValueError(DEMO_INFRASTRUCTURE_MESSAGE)
    if dev_mode and not infrastructure.is_mock:
        raise ValueError("Refusing mock AssumeRole against a real infrastructure")

    if infrastructure.is_mock:
        synthesized = synthesize_assumed_role_metadata(infrastructure)
        return {key: synthesized[key] for key in CREDENTIAL_KEYS}

    return _assume_role_with_fallback(infrastructure, mode)
