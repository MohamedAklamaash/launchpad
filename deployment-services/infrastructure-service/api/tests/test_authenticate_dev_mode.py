"""SEAM 1 + H3 guard tests for authenticate_infrastructure.

Dev mode: writes synthesized fake creds to infra.metadata, marks authenticated,
and never touches boto3. Prod mode: still calls the real STS seam. H3 promotion
guard: mismatched is_mock / mode raises before any AWS work.
"""
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.cloud_providers.aws import authenticate as auth_mod
from api.cloud_providers.aws import trust as trust_mod


@pytest.fixture
def make_user(db):
    from api.models.user import User

    def _make():
        return User.objects.create(
            id=uuid.uuid4(),
            email=f"u-{uuid.uuid4()}@example.com",
            user_name="tester",
        )

    return _make


@pytest.fixture
def make_infra(db, make_user):
    from api.models.infrastructure import Infrastructure

    def _make(*, is_mock=False, code="123456789012", metadata=None, compute_type="ecs_fargate"):
        infra = Infrastructure.objects.create(
            user=make_user(),
            name=f"infra-{uuid.uuid4()}",
            cloud_provider="aws",
            max_cpu=1.0,
            max_memory=2.0,
            code=code,
            metadata=metadata,
            compute_type=compute_type,
        )
        if is_mock:
            # is_mock is editable=False; set directly and persist.
            type(infra).objects.filter(id=infra.id).update(is_mock=True)
            infra.refresh_from_db()
        return infra

    return _make


def _force_mode(dev: bool):
    """Patch the is_dev_mode used inside the authenticate module."""
    return patch.object(auth_mod, "is_dev_mode", return_value=dev)


# Credentials are returned to the caller and never persisted: metadata is redacted only at
# the API boundary, so a stored copy would still reach DB backups and replicas.
_CRED_KEYS = {"aws_access_key_id", "aws_secret_access_key", "aws_session_token"}


# --- SEAM 1: dev mode mock path -------------------------------------------

def test_dev_mode_synthesizes_creds_and_never_calls_boto3(make_infra):
    infra = make_infra(is_mock=True, metadata={"aws_region": "us-east-1"})

    with _force_mode(True), patch.object(trust_mod, "boto3") as boto3_mock:
        boto3_mock.client.side_effect = AssertionError("boto3.client must not be called in dev mode")
        creds = auth_mod.authenticate_infrastructure(infra)

    assert creds["aws_access_key_id"].startswith("ASIAMOCK")
    assert creds["aws_session_token"]

    infra.refresh_from_db()
    assert infra.is_cloud_authenticated is True
    assert infra.metadata["is_mock"] is True
    assert not _CRED_KEYS & infra.metadata.keys()


def test_dev_mode_saves_the_reported_trust_mode(make_infra):
    infra = make_infra(is_mock=True, metadata={"aws_region": "us-east-1"})

    with _force_mode(True):
        auth_mod.authenticate_infrastructure(infra, trust_mod.WEB_IDENTITY)

    infra.refresh_from_db()
    assert trust_mod.trust_mode(infra) == trust_mod.WEB_IDENTITY


@pytest.mark.parametrize("compute_type,duration", [("ecs_fargate", 3600), ("eks", 7200)])
def test_prod_mode_calls_real_sts_assume_role(make_infra, compute_type, duration):
    import datetime

    infra = make_infra(is_mock=False, metadata={}, compute_type=compute_type)
    fake_sts = MagicMock()
    fake_sts.assume_role.return_value = {
        "Credentials": {
            "AccessKeyId": "AKIAREAL",
            "SecretAccessKey": "realsecret",
            "SessionToken": "realtoken",
            "Expiration": datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc),
        }
    }

    with _force_mode(False), patch.object(trust_mod, "boto3") as boto3_mock:
        boto3_mock.client.return_value = fake_sts
        creds = auth_mod.authenticate_infrastructure(infra)

    boto3_mock.client.assert_called_once()
    fake_sts.assume_role.assert_called_once()
    assert fake_sts.assume_role.call_args.kwargs["DurationSeconds"] == duration
    assert creds["aws_access_key_id"] == "AKIAREAL"

    infra.refresh_from_db()
    assert infra.is_cloud_authenticated is True
    assert not _CRED_KEYS & infra.metadata.keys()


# --- H3 promotion guard ----------------------------------------------------

def test_real_seam_refuses_mock_infra_in_prod(make_infra):
    infra = make_infra(is_mock=True, metadata={})
    with _force_mode(False), patch.object(trust_mod, "boto3") as boto3_mock, \
            pytest.raises(ValueError, match="created in demo mode"):
        auth_mod.authenticate_infrastructure(infra)
    boto3_mock.client.assert_not_called()


def test_mock_seam_refuses_real_infra_in_dev(make_infra):
    infra = make_infra(is_mock=False, metadata={})
    with _force_mode(True), patch.object(trust_mod, "boto3") as boto3_mock, \
            pytest.raises(ValueError, match="real infrastructure"):
        auth_mod.authenticate_infrastructure(infra)
    boto3_mock.client.assert_not_called()
