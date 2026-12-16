"""Keyless (web identity) infrastructures get AWS sessions from infrastructure-service's internal
session-credentials broker; application-service never holds the signing key or a token."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aws import keyless_session
from aws import platform_builder_credentials as pbc
from aws import session as S
from botocore.exceptions import ClientError

FUTURE = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
BROKERED = {"access_key_id": "ASIAKEYLESS", "secret_access_key": "SK", "session_token": "TK",
            "expiration": FUTURE.isoformat()}


def _infra(trust_mode=None):
    identity = {"trust_mode": trust_mode} if trust_mode else None
    return SimpleNamespace(code="123456789012", id="0b0c6a3e-5d7f-4a0e-9e3c-1f2a3b4c5d6e", metadata={},
                           provider_identity=identity, is_mock=False, save=MagicMock())


@pytest.fixture
def broker(monkeypatch):
    calls = []

    def fetch(infra, **kwargs):
        calls.append(kwargs)
        return dict(BROKERED)

    monkeypatch.setattr(S, "fetch_session_credentials", fetch)
    monkeypatch.setattr(pbc, "fetch_session_credentials", fetch)
    return calls


def _no_sts(*a, **k):
    raise AssertionError("keyless infrastructures must not call STS from application-service")


def test_keyless_infrastructure_uses_the_broker_and_never_sts(monkeypatch, broker):
    monkeypatch.setattr(S.boto3, "client", _no_sts)
    out = S._assume_role_raw(_infra("web_identity"))
    assert out == {"access_key": "ASIAKEYLESS", "secret_key": "SK", "token": "TK", "expiry_time": FUTURE.isoformat()}
    assert broker == [{}]


def test_external_id_infrastructure_keeps_assume_role(monkeypatch, broker):
    sts = MagicMock()
    sts.assume_role.return_value = {"Credentials": {"AccessKeyId": "AK", "SecretAccessKey": "SK",
                                                    "SessionToken": "TK", "Expiration": FUTURE}}
    monkeypatch.setattr(S.boto3, "client", lambda *a, **k: sts)
    monkeypatch.setattr(S, "require_platform_aws_configured", lambda: None)
    S._assume_role_raw(_infra())
    assert sts.assume_role.call_args.kwargs["ExternalId"] == "0b0c6a3e-5d7f-4a0e-9e3c-1f2a3b4c5d6e"
    assert broker == []


def test_access_denied_on_external_id_falls_back_to_the_broker(monkeypatch, broker):
    """The infrastructure switched to keyless trust before its mirrored identity caught up."""
    sts = MagicMock()
    sts.assume_role.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "AssumeRole")
    monkeypatch.setattr(S.boto3, "client", lambda *a, **k: sts)
    monkeypatch.setattr(S, "require_platform_aws_configured", lambda: None)
    assert S._assume_role_raw(_infra())["access_key"] == "ASIAKEYLESS"


def test_access_denied_is_kept_when_the_broker_does_not_know_the_infrastructure(monkeypatch):
    sts = MagicMock()
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "AssumeRole")
    sts.assume_role.side_effect = denied
    monkeypatch.setattr(S.boto3, "client", lambda *a, **k: sts)
    monkeypatch.setattr(S, "require_platform_aws_configured", lambda: None)

    def not_found(infra, **kwargs):
        raise keyless_session.KeylessSessionError("Infrastructure not found", status_code=404)

    monkeypatch.setattr(S, "fetch_session_credentials", not_found)
    with pytest.raises(ClientError) as excinfo:
        S._assume_role_raw(_infra())
    assert excinfo.value is denied


def test_other_sts_errors_do_not_fall_back(monkeypatch, broker):
    sts = MagicMock()
    sts.assume_role.side_effect = ClientError({"Error": {"Code": "Throttling"}}, "AssumeRole")
    monkeypatch.setattr(S.boto3, "client", lambda *a, **k: sts)
    monkeypatch.setattr(S, "require_platform_aws_configured", lambda: None)
    with pytest.raises(ClientError):
        S._assume_role_raw(_infra())
    assert broker == []


def test_keyless_build_push_credential_is_scoped_by_session_policy(monkeypatch, broker):
    monkeypatch.setattr(pbc.boto3, "client", _no_sts)
    creds = pbc._assume_scoped_role(_infra("web_identity"), "my-repo", "us-east-1")
    assert creds["AccessKeyId"] == "ASIAKEYLESS"
    assert creds["Expiration"] == FUTURE
    (call,) = broker
    assert call["purpose"] == "build" and call["duration_seconds"] == pbc.SESSION_DURATION_SECONDS
    assert call["policy"] == pbc._session_policy("us-east-1", "123456789012", "my-repo")


def test_keyless_build_access_denied_asks_for_a_refresh(monkeypatch):
    def denied(infra, **kwargs):
        raise keyless_session.KeylessSessionError("denied", status_code=502, code="AccessDenied")

    monkeypatch.setattr(pbc, "fetch_session_credentials", denied)
    from api.services.policy_errors import PolicyRefreshRequiredError

    with pytest.raises(PolicyRefreshRequiredError):
        pbc._assume_scoped_role(_infra("web_identity"), "my-repo", "us-east-1")


class _Response:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body


@pytest.mark.parametrize("status_code,body,message", [
    (404, {"error": "Infrastructure not found"}, "Infrastructure not found"),
    (200, {"access_key_id": "A"}, "incomplete"),
    (502, {"error": "Launchpad could not assume the role (AccessDenied)", "code": "AccessDenied"}, "AccessDenied"),
])
def test_client_maps_broker_answers(monkeypatch, settings, status_code, body, message):
    settings.INFRASTRUCTURE_SERVICE_URL = "http://infra:8000"
    settings.INTERNAL_AUTH_TOKEN = "t" * 40
    settings.SESSION_BROKER_TOKEN = "s" * 40
    sent = {}

    class Client:
        def __init__(self, **kwargs):
            pass

        def post(self, path, json=None, headers=None, timeout=None):
            sent.update(path=path, json=json, headers=headers)
            return _Response(status_code, body)

    monkeypatch.setattr("shared.resilience.http_client.ResilientHttpClient", Client)
    with pytest.raises(keyless_session.KeylessSessionError, match=message):
        keyless_session.fetch_session_credentials(_infra("web_identity"))
    assert sent["path"] == keyless_session.PATH
    assert sent["headers"] == {"X-INTERNAL-TOKEN": "t" * 40, "X-Session-Broker-Token": "s" * 40}
    assert sent["json"]["infrastructure_id"] == "0b0c6a3e-5d7f-4a0e-9e3c-1f2a3b4c5d6e"
