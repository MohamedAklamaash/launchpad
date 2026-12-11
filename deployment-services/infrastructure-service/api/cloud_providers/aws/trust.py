"""How Launchpad gets temporary credentials for a customer's LaunchpadDeploymentRole.

Two trust modes coexist, stored per infrastructure in `provider_identity.trust_mode`:

external_id   the platform IAM user calls sts:AssumeRole with ExternalId = infrastructure id.
              Needs Launchpad AWS keys. Every infrastructure connected before keyless trust.
web_identity  infrastructure-service signs a 5-minute token (sub = infra:<id>, aud = sts.amazonaws.com)
              and calls sts:AssumeRoleWithWebIdentity, an unsigned call: no Launchpad AWS keys.

New infrastructures get `default_trust_mode()`: web_identity once Launchpad's OIDC issuer is
configured, unless AWS_DEFAULT_TRUST_MODE=external_id (rollback). An infrastructure only moves to
web_identity after Launchpad has assumed its role that way (onboarding or the refresh callback).
"""
import logging
import time

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

EXTERNAL_ID = "external_id"
WEB_IDENTITY = "web_identity"
TRUST_MODES = (EXTERNAL_ID, WEB_IDENTITY)
ROLE_NAME = "LaunchpadDeploymentRole"
WEB_IDENTITY_AUDIENCE = "sts.amazonaws.com"
SUBJECT_PREFIX = "infra:"
_IDP_RETRIES = 2
_STS_CONFIG = {"connect_timeout": 5, "read_timeout": 10, "retries": {"max_attempts": 2}}


class TrustUnavailable(Exception):
    """This deployment cannot use the infrastructure's trust mode (keys or issuer not configured)."""


def role_arn(infra) -> str:
    return f"arn:aws:iam::{infra.code}:role/{ROLE_NAME}"


def web_identity_subject(infra) -> str:
    return f"{SUBJECT_PREFIX}{infra.id}"


def trust_mode(infra) -> str:
    identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
    mode = identity.get("trust_mode")
    return mode if mode in TRUST_MODES else EXTERNAL_ID


def issuer_configured() -> bool:
    from api.services import oidc_issuer

    return oidc_issuer.configured()


def default_trust_mode() -> str:
    from api.common.envs.application import keyless_trust_default

    return WEB_IDENTITY if keyless_trust_default() and issuer_configured() else EXTERNAL_ID


def available(mode) -> bool:
    if mode == WEB_IDENTITY:
        return issuer_configured()
    from api.common.envs.application import PLATFORM_AWS_ENV_VARS
    from shared.mode import platform_aws_configured

    return platform_aws_configured(PLATFORM_AWS_ENV_VARS)


def with_trust_mode(identity, mode) -> dict:
    return {**(identity if isinstance(identity, dict) else {}), "trust_mode": mode}


def _external_id(infra, duration, session_name, policy):
    from api.common.envs.application import app_config, require_platform_aws_configured

    require_platform_aws_configured()
    sts = boto3.client(
        "sts", aws_access_key_id=app_config.aws_access_key_id,
        aws_secret_access_key=app_config.aws_secret_access_key, config=Config(**_STS_CONFIG),
    )
    kwargs = {"RoleArn": role_arn(infra), "RoleSessionName": session_name, "ExternalId": str(infra.id),
                  "DurationSeconds": duration}
    if policy:
        kwargs["Policy"] = policy
    return sts.assume_role(**kwargs)


def _web_identity(infra, duration, session_name, policy):
    from api.services import oidc_issuer

    if not oidc_issuer.configured():
        raise TrustUnavailable("Launchpad's OIDC issuer is not configured on this deployment")
    # Unsigned: AssumeRoleWithWebIdentity takes no AWS credentials, and resolving a credential
    # chain here would only find none (or IMDS timeouts) in a keyless container.
    sts = boto3.client("sts", region_name="us-east-1", config=Config(signature_version=UNSIGNED, **_STS_CONFIG))
    for attempt in range(_IDP_RETRIES + 1):
        token = oidc_issuer.mint(web_identity_subject(infra), WEB_IDENTITY_AUDIENCE)
        kwargs = {"RoleArn": role_arn(infra), "RoleSessionName": session_name, "WebIdentityToken": token.token,
                      "DurationSeconds": duration}
        if policy:
            kwargs["Policy"] = policy
        try:
            return sts.assume_role_with_web_identity(**kwargs)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "IDPCommunicationError" or attempt == _IDP_RETRIES:
                raise
            logger.warning("STS could not reach Launchpad's issuer for infra %s; retrying", infra.id)
            time.sleep(1 + attempt)
    raise AssertionError("unreachable")


_ASSUMERS = {EXTERNAL_ID: _external_id, WEB_IDENTITY: _web_identity}


def assume(infra, duration_seconds, *, mode=None, session_name=None, policy=None) -> dict:
    """Raw STS response for the infrastructure's role in `mode` (default: its stored trust mode)."""
    mode = mode or trust_mode(infra)
    return _ASSUMERS[mode](infra, duration_seconds, session_name or f"launchpad-{infra.id}", policy)
