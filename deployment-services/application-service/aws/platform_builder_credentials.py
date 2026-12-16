import base64
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import boto3
from api.common.envs.application import app_config
from api.services.policy_errors import PolicyRefreshRequiredError
from botocore.config import Config
from botocore.exceptions import ClientError
from shared.mode import is_dev_mode

from aws.ecr import ECRClient
from aws.keyless_session import (
    KeylessSessionError,
    fetch_session_credentials,
    uses_keyless_trust,
)
from aws.session import gate_mismatch

logger = logging.getLogger(__name__)

SESSION_DURATION_SECONDS = 900

_ACCESS_DENIED_CODES = {"AccessDenied", "AccessDeniedException"}

_ECR_REPO_NAME_RE = re.compile(r"^(?:[a-z0-9]+(?:[._-][a-z0-9]+)*/)*[a-z0-9]+(?:[._-][a-z0-9]+)*$")
_ECR_REPO_NAME_MAX_LENGTH = 256

_PUSH_ACTIONS = (
    "ecr:BatchCheckLayerAvailability",
    "ecr:InitiateLayerUpload",
    "ecr:UploadLayerPart",
    "ecr:CompleteLayerUpload",
    "ecr:PutImage",
    "ecr:BatchGetImage",
)


class InvalidPushRepositoryError(ValueError):
    pass


@dataclass(frozen=True, repr=False)
class PushCredential:
    registry: str
    username: str
    password: str
    expires_at: datetime

    def docker_config_json(self) -> dict:
        auth = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        return {"auths": {self.registry: {"auth": auth}}}

    def __repr__(self) -> str:
        return (
            f"PushCredential(registry={self.registry!r}, username={self.username!r}, "
            f"password='***', expires_at={self.expires_at!r})"
        )


def _session_policy(region: str, account_id: str, repository_name: str) -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": "ecr:GetAuthorizationToken",
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": list(_PUSH_ACTIONS),
                "Resource": f"arn:aws:ecr:{region}:{account_id}:repository/{repository_name}",
            },
        ],
    }


def _validate_repository_name(infrastructure, repository_name: str) -> None:
    if (
        not repository_name
        or len(repository_name) > _ECR_REPO_NAME_MAX_LENGTH
        or not _ECR_REPO_NAME_RE.match(repository_name)
    ):
        raise InvalidPushRepositoryError(f"'{repository_name}' is not a valid ECR repository name")

    from api.models.environment import Environment

    environment = Environment.objects.filter(infrastructure_id=infrastructure.id).first()
    expected = environment and ECRClient.repository_name_from_url(environment.ecr_repository_url)
    if not expected or repository_name != expected:
        raise InvalidPushRepositoryError(
            "repository_name does not match this infrastructure's provisioned ECR repository"
        )


def _abort_if_exited(infrastructure) -> None:
    from api.models.infrastructure import Infrastructure
    from api.services.exit_enforcement import InfrastructureExitedError

    exited_at = (
        Infrastructure.objects.filter(id=infrastructure.id).values_list("exited_at", flat=True).first()
    )
    if exited_at is not None:
        raise InfrastructureExitedError(
            "Infrastructure exited — refusing to mint an ECR push credential."
        )


def _raise_mapped_error(exc: ClientError, action: str):
    code = exc.response.get("Error", {}).get("Code", "Unknown")
    if code in _ACCESS_DENIED_CODES:
        raise PolicyRefreshRequiredError(
            "Launchpad's IAM role in your AWS account is missing the ECR push "
            "permissions. Re-run the refresh policy script and try again.",
            denied_actions=[action],
        ) from exc
    raise exc


def _assume_scoped_role(infrastructure, repository_name: str, region: str) -> dict:
    policy = _session_policy(region, infrastructure.code, repository_name)
    if uses_keyless_trust(infrastructure):
        try:
            creds = fetch_session_credentials(infrastructure, purpose="build",
                                              duration_seconds=SESSION_DURATION_SECONDS, policy=policy)
        except KeylessSessionError as e:
            if e.code in _ACCESS_DENIED_CODES:
                raise PolicyRefreshRequiredError(
                    "Launchpad could not assume its role in your AWS account. Re-run the refresh policy "
                    "script and try again.", denied_actions=["sts:AssumeRoleWithWebIdentity"],
                ) from None
            raise
        return {"AccessKeyId": creds["access_key_id"], "SecretAccessKey": creds["secret_access_key"],
                "SessionToken": creds["session_token"],
                "Expiration": datetime.fromisoformat(str(creds["expiration"]).replace("Z", "+00:00"))}
    sts_client = boto3.client(
        "sts",
        aws_access_key_id=app_config.aws_access_key_id,
        aws_secret_access_key=app_config.aws_secret_access_key,
        config=Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2}),
    )
    try:
        response = sts_client.assume_role(
            RoleArn=f"arn:aws:iam::{infrastructure.code}:role/LaunchpadDeploymentRole",
            RoleSessionName=f"launchpad-build-{infrastructure.id}",
            ExternalId=str(infrastructure.id),
            DurationSeconds=SESSION_DURATION_SECONDS,
            Policy=json.dumps(policy),
        )
    except ClientError as e:
        _raise_mapped_error(e, "sts:AssumeRole")
    return response["Credentials"]


def _get_authorization_token(credentials: dict, region: str) -> dict:
    ecr_client = boto3.client(
        "ecr",
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        region_name=region,
        config=Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2}),
    )
    try:
        response = ecr_client.get_authorization_token()
    except ClientError as e:
        _raise_mapped_error(e, "ecr:GetAuthorizationToken")
    auth_data = response["authorizationData"][0]
    return auth_data


def _mock_push_credential(infrastructure, repository_name: str, region: str) -> PushCredential:
    logger.warning(
        "MOCK ECR push credential minted in dev mode (no AWS calls)",
        extra={"infra_id": str(infrastructure.id), "is_mock": True},
    )
    account_id = infrastructure.code or "000000000000"
    seed = hashlib.md5(f"{infrastructure.id}:{repository_name}".encode()).hexdigest()[:12]
    return PushCredential(
        registry=f"{account_id}.dkr.ecr.{region}.amazonaws.com",
        username="AWS",
        password=f"mock-ecr-token-{seed}",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=SESSION_DURATION_SECONDS),
    )


def _mint_real_push_credential(infrastructure, repository_name: str, region: str) -> PushCredential:
    credentials = _assume_scoped_role(infrastructure, repository_name, region)
    auth_data = _get_authorization_token(credentials, region)

    token = base64.b64decode(auth_data["authorizationToken"]).decode()
    username, _, password = token.partition(":")
    registry = auth_data.get(
        "proxyEndpoint", f"https://{infrastructure.code}.dkr.ecr.{region}.amazonaws.com"
    ).removeprefix("https://")

    ecr_expires_at = auth_data["expiresAt"]
    if not isinstance(ecr_expires_at, datetime):
        ecr_expires_at = datetime.fromisoformat(str(ecr_expires_at))
    expires_at = min(ecr_expires_at, credentials["Expiration"])

    logger.info(
        "Minted scoped ECR push credential",
        extra={
            "infra_id": str(infrastructure.id),
            "repository_name": repository_name,
            "expires_at": expires_at.isoformat(),
        },
    )
    return PushCredential(registry=registry, username=username, password=password, expires_at=expires_at)


def mint_push_credential(infrastructure, repository_name: str) -> PushCredential:
    _validate_repository_name(infrastructure, repository_name)

    if gate_mismatch(infrastructure):
        raise ValueError("AWS access is misconfigured for this infrastructure")

    _abort_if_exited(infrastructure)

    region = (infrastructure.metadata or {}).get("aws_region", "us-west-2")

    if is_dev_mode(app_config.mode):
        return _mock_push_credential(infrastructure, repository_name, region)

    return _mint_real_push_credential(infrastructure, repository_name, region)
