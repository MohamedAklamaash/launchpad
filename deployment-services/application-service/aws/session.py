import logging
import os
import threading
from collections import OrderedDict
from datetime import datetime, timezone

import boto3
from api.common.envs.application import app_config, require_platform_aws_configured
from api.mock.mock_session import DEFAULT_REGION, MOCK_ACCOUNT_ID, MockSession
from botocore.config import Config
from botocore.credentials import RefreshableCredentials
from botocore.exceptions import ClientError
from botocore.session import get_session as _get_botocore_session
from shared.mode import PlatformAwsNotConfigured, is_dev_mode

from aws.keyless_session import (
    KeylessSessionError,
    fetch_session_credentials,
    uses_keyless_trust,
)

logger = logging.getLogger(__name__)


def _is_mock_infrastructure(infrastructure) -> bool:
    return bool(getattr(infrastructure, "is_mock", False))


def _build_mock_session(infrastructure) -> MockSession:
    metadata = infrastructure.metadata or {}
    region = metadata.get("aws_region", DEFAULT_REGION)
    account_id = infrastructure.code or MOCK_ACCOUNT_ID
    logger.warning(
        "MOCK boto3 session created in dev mode (no AWS calls)",
        extra={"infra_id": str(infrastructure.id), "is_mock": True},
    )
    return MockSession(region=region, account_id=account_id, infra_id=str(infrastructure.id))

BOTO3_CONFIG = Config(
    retries={
        'max_attempts': int(os.environ.get('AWS_MAX_RETRY_ATTEMPTS', '10')),
        'mode': os.environ.get('AWS_RETRY_MODE', 'adaptive')
    },
    connect_timeout=int(os.environ.get('AWS_CONNECT_TIMEOUT', '10')),
    read_timeout=int(os.environ.get('AWS_READ_TIMEOUT', '60'))
)

_last_refresh: OrderedDict = OrderedDict()
_last_refresh_lock = threading.Lock()
_MAX_REFRESH_ENTRIES = 500
_REFRESH_RATE_LIMIT_SECONDS = 60


def gate_mismatch(infrastructure) -> bool:
    return _is_mock_infrastructure(infrastructure) != is_dev_mode(app_config.mode)


def create_boto3_session(infrastructure, config=None):
    dev_mode = is_dev_mode(app_config.mode)
    if _is_mock_infrastructure(infrastructure) and not dev_mode:
        raise ValueError("Refusing real AWS session against a mock infrastructure")
    if dev_mode and not _is_mock_infrastructure(infrastructure):
        raise ValueError("Refusing mock AWS session against a real infrastructure")
    if _is_mock_infrastructure(infrastructure):
        return _build_mock_session(infrastructure)

    if not infrastructure.code:
        raise ValueError("Infrastructure not authenticated with AWS")

    return _build_real_session(infrastructure, config=config)


def get_boto3_config():
    return BOTO3_CONFIG


def _refresh_credentials(infrastructure):
    if _is_mock_infrastructure(infrastructure):
        logger.warning(
            "MOCK credential refresh skipped in dev mode (no STS)",
            extra={"infra_id": str(infrastructure.id), "is_mock": True},
        )
        return

    infra_id = str(infrastructure.id)
    now = datetime.now(timezone.utc).timestamp()

    with _last_refresh_lock:
        last = _last_refresh.get(infra_id, 0)
        if now - last < _REFRESH_RATE_LIMIT_SECONDS:
            logger.info(f"Skipping credential refresh for {infra_id} — rate limited (last refresh {int(now - last)}s ago)")
            return
        _last_refresh[infra_id] = now
        _last_refresh.move_to_end(infra_id)
        if len(_last_refresh) > _MAX_REFRESH_ENTRIES:
            _last_refresh.popitem(last=False)

    _assume_role_raw(infrastructure)
    logger.info(f"Refreshed credentials for infrastructure {infra_id}")


def _keyless_credentials(infrastructure) -> dict:
    creds = fetch_session_credentials(infrastructure)
    return {
        "access_key": creds["access_key_id"],
        "secret_key": creds["secret_access_key"],
        "token": creds["session_token"],
        "expiry_time": creds["expiration"],
    }


def _assume_role_raw(infrastructure, config=None) -> dict:
    """Keyless infrastructures go through infrastructure-service. The rest assume the role with
    ExternalId; if that is refused (or platform keys are gone) the infrastructure may have switched
    to keyless trust before its mirrored identity caught up, so the broker is tried once."""
    if uses_keyless_trust(infrastructure):
        return _keyless_credentials(infrastructure)
    try:
        return _assume_role_with_external_id(infrastructure, config=config)
    except (ClientError, PlatformAwsNotConfigured) as original:
        if isinstance(original, ClientError) and \
                original.response.get("Error", {}).get("Code") not in ("AccessDenied", "AccessDeniedException"):
            raise
        try:
            return _keyless_credentials(infrastructure)
        except KeylessSessionError:
            raise original from None


def _assume_role_with_external_id(infrastructure, config=None) -> dict:
    require_platform_aws_configured()
    target_account_id = infrastructure.code
    sts_client = boto3.client(
        "sts",
        aws_access_key_id=app_config.aws_access_key_id,
        aws_secret_access_key=app_config.aws_secret_access_key,
        config=config or Config(connect_timeout=5, read_timeout=10, retries={'max_attempts': 2}),
    )
    response = sts_client.assume_role(
        RoleArn=f"arn:aws:iam::{target_account_id}:role/LaunchpadDeploymentRole",
        RoleSessionName=f"launchpad-{infrastructure.id}",
        ExternalId=str(infrastructure.id),
    )
    creds = response["Credentials"]
    expiry = creds["Expiration"]
    expiry_iso = expiry.isoformat() if hasattr(expiry, "isoformat") else str(expiry)
    return {
        "access_key": creds["AccessKeyId"],
        "secret_key": creds["SecretAccessKey"],
        "token": creds["SessionToken"],
        "expiry_time": expiry_iso,
    }


def _build_real_session(infrastructure, config=None):
    metadata = infrastructure.metadata or {}
    region = metadata.get("aws_region", "us-west-2")

    def _refresh():
        return _assume_role_raw(infrastructure, config=config)

    creds = RefreshableCredentials.create_from_metadata(
        metadata=_refresh(), refresh_using=_refresh, method="sts-assume-role",
    )
    botocore_session = _get_botocore_session()
    botocore_session._credentials = creds
    botocore_session.set_config_variable("region", region)
    return boto3.Session(botocore_session=botocore_session)
