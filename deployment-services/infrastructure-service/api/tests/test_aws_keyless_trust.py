"""Keyless AWS trust: sts:AssumeRoleWithWebIdentity with Launchpad's own OIDC tokens.

STS is a stub that behaves like AWS for this flow: it fetches the JWKS from Launchpad's endpoint,
verifies the token (signature by kid, iss, aud against the OIDC provider's client ids, exp) and
then evaluates the role's trust policy conditions (`<issuer>:aud`, `<issuer>:sub`).
"""
import base64
import json
import os
import sys
import time
import types
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
from api.cloud_providers.aws import trust
from api.cloud_providers.registry import ADAPTERS
from api.services import oidc_issuer
from botocore import UNSIGNED
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import Client
from django.urls import include, path
from rest_framework.test import APIRequestFactory
from shared.crypto.github_token import seal

urlpatterns = [path("api/v1/", include("api.routes"))]
pytestmark = [pytest.mark.urls(__name__), pytest.mark.django_db]

ISSUER = "https://launchpad1.aklamaash.me"
HOST = "launchpad1.aklamaash.me"
ACCOUNT = "123456789012"


def _pem():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


PEM_A, PEM_B = _pem(), _pem()


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv("AWS_DEFAULT_TRUST_MODE", raising=False)
    monkeypatch.delenv("LAUNCHPAD_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS", raising=False)
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr(trust.time, "sleep", lambda s: None)
    oidc_issuer._load_keys.cache_clear()
    yield
    oidc_issuer._load_keys.cache_clear()


@pytest.fixture(autouse=True)
def _stub_infra_queue():
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    sys.modules["api.services.infra_queue"] = fake
    yield fake.InfraQueue
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _sealed(pem):
    from api.services.provider_onboarding import _credential_keys

    return seal(pem, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD)


@pytest.fixture
def keyless(monkeypatch):
    def configure(*pems):
        monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
        monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", ",".join(_sealed(p) for p in pems or (PEM_A,)))
        oidc_issuer._load_keys.cache_clear()
    configure()
    return configure


class FakeSts:
    """AssumeRoleWithWebIdentity as AWS evaluates it, against one IAM OIDC provider per account."""

    def __init__(self):
        self.trust = {}            # role arn -> list of subjects its trust policy allows
        self.loose = set()         # role arns whose trust checks aud only (the classic misconfiguration)
        self.last_role = None
        self.client_ids = ["sts.amazonaws.com"]
        self.jwks_cache = None     # STS caches the JWKS; refetch() simulates a cache refresh
        self.calls = []

    def allow(self, infra):
        self.trust.setdefault(trust.role_arn(infra), []).append(trust.web_identity_subject(infra))

    def allow_any_subject(self, infra):
        self.loose.add(trust.role_arn(infra))

    def trust_document(self, role):
        account = role.split(":")[4]
        equals = {f"{HOST}:aud": "sts.amazonaws.com"}
        if role not in self.loose:
            equals[f"{HOST}:sub"] = list(self.trust.get(role, []))
        return {"Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Principal": {"Federated": f"arn:aws:iam::{account}:oidc-provider/{HOST}"},
            "Action": "sts:AssumeRoleWithWebIdentity", "Condition": {"StringEquals": equals}}]}

    def get_role(self, RoleName):
        assert RoleName == "LaunchpadDeploymentRole"
        return {"Role": {"AssumeRolePolicyDocument": self.trust_document(self.last_role)}}

    def refetch(self):
        response = Client().get("/api/v1/oidc/jwks/")
        assert response.status_code == 200
        self.jwks_cache = response.json()

    def _fail(self, code):
        raise ClientError({"Error": {"Code": code, "Message": code}}, "AssumeRoleWithWebIdentity")

    def assume_role_with_web_identity(self, *, RoleArn, RoleSessionName, WebIdentityToken, DurationSeconds,
                                      Policy=None):
        self.calls.append({"RoleArn": RoleArn, "RoleSessionName": RoleSessionName, "DurationSeconds": DurationSeconds,
                               "Policy": Policy, "token": WebIdentityToken})
        if self.jwks_cache is None:
            self.refetch()
        kid = jwt.get_unverified_header(WebIdentityToken).get("kid")
        keys = {k["kid"]: k for k in self.jwks_cache["keys"]}
        if kid not in keys:
            self.refetch()
            keys = {k["kid"]: k for k in self.jwks_cache["keys"]}
            if kid not in keys:
                self._fail("InvalidIdentityToken")
        try:
            claims = jwt.decode(WebIdentityToken, jwt.PyJWK(keys[kid]).key, algorithms=["RS256"],
                                audience=self.client_ids, issuer=ISSUER)
        except jwt.ExpiredSignatureError:
            self._fail("ExpiredToken")
        except jwt.InvalidTokenError:
            self._fail("InvalidIdentityToken")
        if claims["aud"] != "sts.amazonaws.com" or (
                RoleArn not in self.loose and claims["sub"] not in self.trust.get(RoleArn, [])):
            self._fail("AccessDenied")
        self.last_role = RoleArn
        return {"Credentials": {"AccessKeyId": "ASIAWEBIDENTITY", "SecretAccessKey": "secret",
                                "SessionToken": "session", "Expiration": datetime.now(timezone.utc) + timedelta(hours=1)}}


@pytest.fixture
def sts(monkeypatch):
    fake = FakeSts()
    created = []

    def client(service, **kwargs):
        assert service in ("sts", "iam")
        if service == "sts":
            created.append(kwargs)
        else:
            assert kwargs["aws_session_token"] == "session", "the role is read with the session just obtained"
        return fake

    monkeypatch.setattr(trust.boto3, "client", client)
    fake.created = created
    return fake


@pytest.fixture
def make_infra(db):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(*, trust_mode=None, authenticated=False, is_mock=False, compute_type="ecs_fargate", user=None):
        user = user or User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
        return Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1024, max_memory=512,
            code=ACCOUNT, metadata={"aws_region": "us-east-1"}, compute_type=compute_type,
            provider_identity={"trust_mode": trust_mode} if trust_mode else None,
            is_cloud_authenticated=authenticated, is_mock=is_mock,
        )
    return _make


# --- trust mode selection --------------------------------------------------------------------

def test_default_is_external_id_until_the_issuer_is_configured(keyless, monkeypatch):
    assert trust.default_trust_mode() == trust.WEB_IDENTITY
    monkeypatch.setenv("AWS_DEFAULT_TRUST_MODE", "external_id")
    assert trust.default_trust_mode() == trust.EXTERNAL_ID
    monkeypatch.delenv("AWS_DEFAULT_TRUST_MODE")
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS")
    assert trust.default_trust_mode() == trust.EXTERNAL_ID


def test_existing_infrastructures_stay_on_external_id(make_infra, keyless):
    assert trust.trust_mode(make_infra()) == trust.EXTERNAL_ID
    assert trust.trust_mode(make_infra(trust_mode="bogus")) == trust.EXTERNAL_ID
    assert trust.trust_mode(make_infra(trust_mode="web_identity")) == trust.WEB_IDENTITY


def test_capabilities_offer_web_identity_once_keyless(keyless):
    from api.cloud_providers.registry import provider_capabilities

    aws = next(p for p in provider_capabilities() if p["id"] == "aws")["onboarding"]
    assert aws["trust_modes"] == ["external_id", "web_identity"]
    assert aws["default_trust_mode"] == "web_identity"


def test_keyless_deployment_needs_no_platform_aws_values(keyless, monkeypatch):
    from api.common.envs.application import (
        PLATFORM_AWS_ENV_VARS,
        keyless_trust_default,
        required_platform_aws_env_vars,
    )

    assert keyless_trust_default() and required_platform_aws_env_vars() == ()
    monkeypatch.setenv("AWS_DEFAULT_TRUST_MODE", "external_id")
    assert required_platform_aws_env_vars() == PLATFORM_AWS_ENV_VARS


def test_platform_ready_without_keys_when_keyless(keyless, monkeypatch):
    monkeypatch.setenv("DEPLOY_ENV", "production")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN"):
        monkeypatch.setenv(name, "CHANGE_ME")
    ADAPTERS["aws"].check_platform_ready()
    monkeypatch.setenv("AWS_DEFAULT_TRUST_MODE", "external_id")
    from shared.errors.exception import HttpError

    with pytest.raises(HttpError):
        ADAPTERS["aws"].check_platform_ready()


# --- AssumeRoleWithWebIdentity ---------------------------------------------------------------

def test_web_identity_assume_is_unsigned_and_needs_no_platform_keys(make_infra, keyless, sts, monkeypatch):
    infra = make_infra(trust_mode="web_identity")
    sts.allow(infra)
    monkeypatch.setattr("api.common.envs.application.require_platform_aws_configured",
                        lambda: pytest.fail("keyless trust must not need platform AWS keys"))
    response = trust.assume(infra, 3600)
    assert response["Credentials"]["AccessKeyId"] == "ASIAWEBIDENTITY"
    (kwargs,) = sts.created
    assert kwargs["config"].signature_version is UNSIGNED
    assert not {"aws_access_key_id", "aws_secret_access_key"} & set(kwargs)
    (call,) = sts.calls
    assert call["RoleArn"] == f"arn:aws:iam::{ACCOUNT}:role/LaunchpadDeploymentRole"
    assert call["RoleSessionName"] == f"launchpad-{infra.id}"
    claims = jwt.decode(call["token"], options={"verify_signature": False})
    assert claims["sub"] == f"infra:{infra.id}" and claims["aud"] == "sts.amazonaws.com" and claims["iss"] == ISSUER
    assert claims["exp"] - claims["iat"] == 300


def test_token_for_one_infrastructure_cannot_assume_anothers_role(make_infra, keyless, sts):
    """Two infrastructures in different accounts: A's token is refused by B's trust policy, which is
    the ExternalId guarantee carried by `sub`."""
    a, b = make_infra(trust_mode="web_identity"), make_infra(trust_mode="web_identity")
    b.code = "210987654321"
    sts.allow(a)
    sts.allow(b)
    token_for_a = oidc_issuer.mint(trust.web_identity_subject(a), trust.WEB_IDENTITY_AUDIENCE).token
    with pytest.raises(ClientError, match="AccessDenied"):
        sts.assume_role_with_web_identity(RoleArn=trust.role_arn(b), RoleSessionName="x",
                                          WebIdentityToken=token_for_a, DurationSeconds=900)


def test_replayed_token_works_only_for_its_own_role_until_it_expires(make_infra, keyless, sts):
    """STS does not deduplicate jti: a captured token replays for its own role within 5 minutes and
    is refused once it expires. That window is the documented residual risk."""
    infra = make_infra(trust_mode="web_identity")
    sts.allow(infra)
    token = oidc_issuer.mint(trust.web_identity_subject(infra), trust.WEB_IDENTITY_AUDIENCE).token
    for _ in range(2):
        sts.assume_role_with_web_identity(RoleArn=trust.role_arn(infra), RoleSessionName="x",
                                          WebIdentityToken=token, DurationSeconds=900)
    stale = oidc_issuer.mint(trust.web_identity_subject(infra), trust.WEB_IDENTITY_AUDIENCE,
                             now=int(time.time()) - 301).token
    with pytest.raises(ClientError, match="ExpiredToken"):
        sts.assume_role_with_web_identity(RoleArn=trust.role_arn(infra), RoleSessionName="x",
                                          WebIdentityToken=stale, DurationSeconds=900)


def test_wrong_audience_is_refused(make_infra, keyless, sts):
    infra = make_infra(trust_mode="web_identity")
    sts.allow(infra)
    token = oidc_issuer.mint(trust.web_identity_subject(infra), "api://AzureADTokenExchange").token
    with pytest.raises(ClientError, match="InvalidIdentityToken"):
        sts.assume_role_with_web_identity(RoleArn=trust.role_arn(infra), RoleSessionName="x",
                                          WebIdentityToken=token, DurationSeconds=900)


def test_key_rotation_with_a_cached_jwks(make_infra, keyless, sts):
    """STS caches the JWKS. Publishing B before signing with it means a cache taken in between
    already verifies B's tokens; signing with B too early forces a refetch."""
    infra = make_infra(trust_mode="web_identity")
    sts.allow(infra)
    trust.assume(infra, 900)
    keyless(PEM_A, PEM_B)                  # step 1: B published, A still signs
    sts.refetch()                           # STS refreshes its cache at some point
    keyless(PEM_B, PEM_A)                  # step 2: B signs
    trust.assume(infra, 900)
    assert len(sts.calls) == 2
    keyless(PEM_B)                          # step 3: A retired
    sts.refetch()
    keyless(PEM_A)                          # a token signed by the retired key A
    token_a = oidc_issuer.mint(trust.web_identity_subject(infra), trust.WEB_IDENTITY_AUDIENCE).token
    keyless(PEM_B)
    with pytest.raises(ClientError, match="InvalidIdentityToken"):
        sts.assume_role_with_web_identity(RoleArn=trust.role_arn(infra), RoleSessionName="x",
                                          WebIdentityToken=token_a, DurationSeconds=900)


def test_idp_communication_errors_are_retried_with_a_fresh_token(make_infra, keyless, sts):
    infra = make_infra(trust_mode="web_identity")
    sts.allow(infra)
    real = sts.assume_role_with_web_identity
    attempts = []

    def flaky(**kwargs):
        attempts.append(kwargs["WebIdentityToken"])
        if len(attempts) < 3:
            raise ClientError({"Error": {"Code": "IDPCommunicationError"}}, "AssumeRoleWithWebIdentity")
        return real(**kwargs)

    sts.assume_role_with_web_identity = flaky
    trust.assume(infra, 900)
    assert len(attempts) == 3 and len(set(attempts)) == 3


def test_web_identity_without_an_issuer_is_unavailable(make_infra, sts):
    with pytest.raises(trust.TrustUnavailable):
        trust.assume(make_infra(trust_mode="web_identity"), 900)


def test_authenticate_uses_the_stored_mode_and_the_eks_duration(make_infra, keyless, sts, monkeypatch):
    from api.cloud_providers.aws.authenticate import authenticate_infrastructure

    monkeypatch.setattr("api.cloud_providers.aws.authenticate.is_dev_mode", lambda mode: False)
    infra = make_infra(trust_mode="web_identity", compute_type="eks")
    sts.allow(infra)
    creds = authenticate_infrastructure(infra)
    assert creds["aws_access_key_id"] == "ASIAWEBIDENTITY"
    assert sts.calls[0]["DurationSeconds"] == 7200


# --- onboarding callback -----------------------------------------------------------------------

def _onboard(infra, token, **extra):
    from api.views.infrastructure import infrastructure_onboarding_callback

    request = APIRequestFactory().post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": str(infra.id), "account_id": ACCOUNT, "onboarding_token": token, **extra}, format="json")
    return infrastructure_onboarding_callback(request)


def test_onboarding_in_web_identity_mode_proves_the_trust_and_stores_it(make_infra, keyless, sts, monkeypatch):
    monkeypatch.setattr("api.cloud_providers.aws.authenticate.is_dev_mode", lambda mode: False)
    infra = make_infra()
    sts.allow(infra)
    published = []
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer",
                        SimpleNamespace(publish_infra_created=lambda **kw: published.append(kw)), raising=False)
    response = _onboard(infra, infra.issue_onboarding_token(), trust_mode="web_identity")
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.provider_identity == {"trust_mode": "web_identity"}
    assert infra.is_cloud_authenticated
    assert len(sts.calls) == 1
    assert published and published[0]["provider_identity"] == {"trust_mode": "web_identity"}


def test_onboarding_that_cannot_assume_keeps_external_id_and_releases_the_token(make_infra, keyless, sts, monkeypatch):
    monkeypatch.setattr("api.cloud_providers.aws.authenticate.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("api.services.onboarding.time.sleep", lambda s: None)
    infra = make_infra()   # no trust policy for it: AccessDenied
    response = _onboard(infra, infra.issue_onboarding_token(), trust_mode="web_identity")
    assert response.status_code in (401, 403, 502, 503), response.data
    infra.refresh_from_db()
    assert infra.provider_identity is None
    assert infra.onboarding_token_used_at is None


def test_onboarding_in_web_identity_mode_without_an_issuer_is_refused(make_infra):
    infra = make_infra()
    response = _onboard(infra, infra.issue_onboarding_token(), trust_mode="web_identity")
    assert response.status_code == 503
    assert response.data["code"] == "keyless_trust_not_configured"


def test_unknown_trust_mode_is_refused(make_infra, keyless):
    infra = make_infra()
    response = _onboard(infra, infra.issue_onboarding_token(), trust_mode="root")
    assert response.status_code == 400


# --- refresh callback: the keyless migration ----------------------------------------------------

def _refresh(infra, **extra):
    from api.models.script_api_key import ScriptApiKey
    from api.views.script_api_key import infrastructure_policy_refresh_callback

    key = ScriptApiKey.issue(infra.user)
    request = APIRequestFactory().post(
        "/api/v1/infrastructures/policy-refresh/callback/",
        {"infra_id": str(infra.id), "account_id": ACCOUNT, **extra}, format="json", HTTP_X_API_KEY=key)
    return infrastructure_policy_refresh_callback(request)


def test_refresh_migrates_an_external_id_infrastructure_after_proving_the_new_trust(
        make_infra, keyless, sts, monkeypatch):
    infra = make_infra(authenticated=True)
    sts.allow(infra)
    published = []
    monkeypatch.setattr("api.services.onboarding.publish_infrastructure_identity", published.append)
    response = _refresh(infra, trust_mode="web_identity")
    assert response.status_code == 201, response.data
    infra.refresh_from_db()
    assert infra.provider_identity["trust_mode"] == "web_identity"
    assert len(sts.calls) == 1
    assert published and published[0].id == infra.id


def test_refresh_that_cannot_assume_yet_keeps_external_id(make_infra, keyless, sts):
    infra = make_infra(authenticated=True)
    response = _refresh(infra, trust_mode="web_identity")
    assert response.status_code == 409
    assert response.data["code"] == "trust_pending"
    infra.refresh_from_db()
    assert infra.provider_identity is None


def test_refresh_with_an_old_script_cannot_downgrade_a_keyless_infrastructure(make_infra, keyless):
    infra = make_infra(trust_mode="web_identity", authenticated=True)
    response = _refresh(infra)
    assert response.status_code == 409
    assert response.data["code"] == "trust_mode_mismatch"


def test_refresh_downgrade_is_allowed_after_an_operator_rollback(make_infra, keyless, monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_TRUST_MODE", "external_id")
    monkeypatch.setattr("api.cloud_providers.aws.authenticate.assume_role_credentials_only", lambda *a, **k: {})
    monkeypatch.setattr("api.services.onboarding.publish_infrastructure_identity", lambda infra: None)
    infra = make_infra(trust_mode="web_identity", authenticated=True)
    assert _refresh(infra).status_code == 201
    infra.refresh_from_db()
    assert infra.provider_identity["trust_mode"] == "external_id"


def test_refresh_without_mode_change_touches_nothing(make_infra, keyless, sts):
    infra = make_infra(authenticated=True)
    assert _refresh(infra, trust_mode="external_id").status_code == 201
    assert sts.calls == []


# --- internal session-credentials broker -------------------------------------------------------

def _session_credentials(broker_token=True, **body):
    from api.views.infrastructure_internal import infrastructure_session_credentials

    headers = {"HTTP_X_SESSION_BROKER_TOKEN": "b" * 40} if broker_token else {}
    return infrastructure_session_credentials(
        APIRequestFactory().post("/api/v1/internal/infrastructures/session-credentials/", body, format="json",
                                 **headers))


def test_session_credentials_need_the_internal_token(settings):
    from shared.middleware.authentication import EXEMPT_EXACT_PATHS
    from shared.middleware.internal_auth import InternalAuthMiddleware

    route = "/api/v1/internal/infrastructures/session-credentials/"
    assert route not in (Path(__file__).resolve().parents[2] / "core" / "settings.py").read_text()
    assert route in EXEMPT_EXACT_PATHS
    settings.INTERNAL_AUTH_TOKEN = "internal-secret"
    settings.INTERNAL_AUTH_EXEMPT_PATHS = ["/health"]
    settings.INTERNAL_AUTH_EXEMPT_PREFIXES = []
    middleware = InternalAuthMiddleware(lambda request: SimpleNamespace(status_code=200))
    factory = APIRequestFactory()
    assert middleware(factory.post(route)).status_code == 401
    assert middleware(factory.post(route, HTTP_X_INTERNAL_TOKEN="internal-secret")).status_code == 200


def test_session_credentials_for_a_keyless_infrastructure(make_infra, keyless, sts):
    infra = make_infra(trust_mode="web_identity", authenticated=True)
    sts.allow(infra)
    policy = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "ecr:*", "Resource": "*"}]}
    response = _session_credentials(infrastructure_id=str(infra.id), purpose="build", duration_seconds=900,
                                    policy=policy)
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    assert set(response.data) == {"access_key_id", "secret_access_key", "session_token", "expiration"}
    verify, narrowed = sts.calls
    assert verify["Policy"] is None, "the trust is checked with an unnarrowed session first"
    assert narrowed["RoleSessionName"] == f"launchpad-build-{infra.id}"
    assert narrowed["DurationSeconds"] == 900 and '"ecr:*"' in narrowed["Policy"]
    assert "token" not in str(response.data).lower().replace("session_token", "")


@pytest.mark.parametrize("trust_mode,is_mock,authenticated", [
    (None, False, True),              # external_id: application-service assumes the role itself
    ("web_identity", True, True),     # demo infrastructure
    ("web_identity", False, False),   # not connected yet
])
def test_session_credentials_refuse_external_id_mock_and_unconnected(
        make_infra, keyless, sts, trust_mode, is_mock, authenticated):
    infra = make_infra(trust_mode=trust_mode, is_mock=is_mock, authenticated=authenticated)
    response = _session_credentials(infrastructure_id=str(infra.id))
    assert response.status_code == 404
    assert sts.calls == []


def test_session_credentials_refuse_an_exited_infrastructure(make_infra, keyless, sts):
    infra = make_infra(trust_mode="web_identity", authenticated=True)
    infra.exited_at = datetime.now(timezone.utc)
    infra.save(update_fields=["exited_at"])
    assert _session_credentials(infrastructure_id=str(infra.id)).status_code == 404


@pytest.mark.parametrize("body", [
    {"purpose": "admin"}, {"duration_seconds": 899}, {"duration_seconds": 43200},
])
def test_session_credentials_validate_their_input(make_infra, keyless, body):
    infra = make_infra(trust_mode="web_identity", authenticated=True)
    assert _session_credentials(infrastructure_id=str(infra.id), **body).status_code == 400


def test_session_credentials_report_sts_refusals(make_infra, keyless, sts):
    infra = make_infra(trust_mode="web_identity", authenticated=True)  # role does not trust it
    response = _session_credentials(infrastructure_id=str(infra.id))
    assert response.status_code == 502
    assert response.data["code"] == "AccessDenied"


# --- dashboard data ------------------------------------------------------------------------------

def test_infrastructure_response_describes_its_trust_and_hides_a_missing_principal(make_infra, keyless, settings):
    from api.serializers.infrastructure import InfrastructureSerializer

    settings.LAUNCHPAD_PLATFORM_PRINCIPAL_ARN = None
    infra = make_infra()
    data = InfrastructureSerializer.serialize_instance(infra)
    assert data["platform_account_id"] is None and data["platform_user"] is None
    assert data["provider_trust"] == {"mode": "external_id", "default_mode": "web_identity", "issuer": ISSUER,
                                      "audience": "sts.amazonaws.com", "subject": f"infra:{infra.id}"}


def test_trust_status_without_keyless_names_no_issuer(make_infra):
    assert ADAPTERS["aws"].trust_status(make_infra()) == {"mode": "external_id", "default_mode": "external_id"}


def test_session_credentials_need_the_broker_secret(make_infra, keyless, sts, settings):
    infra = make_infra(trust_mode="web_identity", authenticated=True)
    sts.allow(infra)
    assert _session_credentials(broker_token=False, infrastructure_id=str(infra.id)).status_code == 404
    settings.SESSION_BROKER_TOKEN = ""
    assert _session_credentials(infrastructure_id=str(infra.id)).status_code == 404
    assert sts.calls == []


# --- the customer's trust policy must pin aud and sub ---------------------------------------------

def test_aud_only_trust_lets_sts_in_but_launchpad_refuses_it(make_infra, keyless, sts):
    """Another tenant creates an infrastructure with the victim's account id. If the victim's role
    trusted the issuer with aud only, STS would accept the attacker's token; Launchpad reads the
    trust policy and refuses before using the session."""
    attacker = make_infra()
    sts.allow_any_subject(attacker)
    with pytest.raises(trust.TrustTooBroad, match="sub is missing"):
        trust.assume(attacker, 900, mode=trust.WEB_IDENTITY)


def test_onboarding_against_an_aud_only_trust_is_refused(make_infra, keyless, sts, monkeypatch):
    monkeypatch.setattr("api.cloud_providers.aws.authenticate.is_dev_mode", lambda mode: False)
    infra = make_infra()
    sts.allow_any_subject(infra)
    response = _onboard(infra, infra.issue_onboarding_token(), trust_mode="web_identity")
    assert response.status_code == 400
    assert "pin Launchpad's tokens" in response.data["error"]
    infra.refresh_from_db()
    assert not infra.is_cloud_authenticated and infra.provider_identity is None
    assert infra.onboarding_token_used_at is None


def _doc(condition, action="sts:AssumeRoleWithWebIdentity", federated=f"arn:aws:iam::{ACCOUNT}:oidc-provider/{HOST}"):
    return {"Statement": [{"Effect": "Allow", "Principal": {"Federated": federated}, "Action": action,
                           "Condition": condition}]}


@pytest.mark.parametrize("condition,problem", [
    ({"StringLike": {f"{HOST}:sub": "infra:*", f"{HOST}:aud": "sts.amazonaws.com"}}, "StringEquals"),
    ({"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com", f"{HOST}:sub": "infra:*"}}, "not an exact"),
    ({"StringEquals": {f"{HOST}:aud": ["sts.amazonaws.com", "x"], f"{HOST}:sub": "infra:{id}"}}, "aud must equal"),
    ({"StringEquals": {f"{HOST}:sub": "infra:{id}"}}, "aud must equal"),
    ({"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com", f"{HOST}:sub": "infra:someone-else"}}, "does not list"),
    ({}, "StringEquals"),
])
def test_trust_policy_shapes_that_are_refused(make_infra, condition, problem):
    infra = make_infra()
    condition = json.loads(json.dumps(condition).replace("{id}", str(infra.id)))
    problems = trust.web_identity_trust_problems(_doc(condition), infra, HOST)
    assert any(problem in p for p in problems), problems


def _pinned(infra):
    return {"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com", f"{HOST}:sub": f"infra:{infra.id}"}}


AUD_ONLY = {"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com"}}
PROVIDER = f"arn:aws:iam::{ACCOUNT}:oidc-provider/{HOST}"


@pytest.mark.parametrize("broad", [
    {"Action": "sts:AssumeRole*", "Principal": {"Federated": PROVIDER}, "Condition": AUD_ONLY},
    {"Action": "STS:AssumeRoleWithWebIdentity", "Principal": {"Federated": PROVIDER}, "Condition": AUD_ONLY},
    {"Action": "sts:AssumeRoleWith?ebIdentity", "Principal": {"Federated": PROVIDER}, "Condition": AUD_ONLY},
    {"Action": ["sts:TagSession", "sts:*"], "Principal": {"Federated": [PROVIDER]}},
    {"NotAction": "sts:AssumeRole", "Principal": {"Federated": PROVIDER}, "Condition": AUD_ONLY},
    {"Action": "sts:AssumeRoleWithWebIdentity", "Principal": "*", "Condition": AUD_ONLY},
    {"Action": "sts:AssumeRoleWithWebIdentity", "Principal": {"AWS": "*"}},
    {"Action": "sts:AssumeRoleWithWebIdentity", "Principal": {"Federated": "*"}, "Condition": AUD_ONLY},
    {"Action": "sts:AssumeRoleWithWebIdentity", "NotPrincipal": {"AWS": "arn:aws:iam::1:root"}},
], ids=["action-wildcard", "action-case", "action-question-mark", "sts-star-list", "not-action",
        "principal-star", "aws-star", "federated-star", "not-principal"])
def test_a_broad_statement_beside_a_pinned_one_is_refused(make_infra, broad):
    """IAM matches actions case-insensitively with wildcards and treats "*" principals as anyone, so a
    second statement in any of these shapes admits other Launchpad subjects even though the first
    statement pins this infrastructure."""
    infra = make_infra()
    pinned = _doc(_pinned(infra))["Statement"][0]
    document = {"Statement": [pinned, {"Effect": "Allow", **broad}]}
    assert trust.web_identity_trust_problems(document, infra, HOST) != []


@pytest.mark.parametrize("other", [
    {"Effect": "Deny", "Action": "sts:*", "Principal": "*", "Condition": AUD_ONLY},
    {"Effect": "Allow", "Action": "sts:AssumeRole", "Principal": {"AWS": "arn:aws:iam::1:user/launchpad"},
     "Condition": {"StringEquals": {"sts:ExternalId": ["x"]}}},
    {"Effect": "Allow", "Action": "sts:AssumeRoleWithWebIdentity",
     "Principal": {"Federated": f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"}},
    {"Effect": "Allow", "NotAction": "sts:AssumeRoleWith*", "Principal": "*"},
], ids=["deny", "external-id", "other-provider", "not-action-excluding-web-identity"])
def test_statements_that_cannot_admit_launchpad_tokens_are_ignored(make_infra, other):
    infra = make_infra()
    document = {"Statement": [_doc(_pinned(infra))["Statement"][0], other]}
    assert trust.web_identity_trust_problems(document, infra, HOST) == []


def test_a_pinned_wildcard_principal_statement_is_accepted(make_infra):
    """Only Launchpad's provider can satisfy conditions on <issuer host>:aud/sub, so a "*" principal
    that pins both is as narrow as naming the provider."""
    infra = make_infra()
    document = {"Statement": [{"Effect": "Allow", "Principal": "*", "Action": "sts:AssumeRoleWithWebIdentity",
                               "Condition": _pinned(infra)}]}
    assert trust.web_identity_trust_problems(document, infra, HOST) == []


def test_exact_trust_policy_is_accepted_including_sibling_subjects(make_infra):
    infra = make_infra()
    condition = {"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com",
                                  f"{HOST}:sub": [f"infra:{uuid.uuid4()}", f"infra:{infra.id}"]}}
    assert trust.web_identity_trust_problems(_doc(condition), infra, HOST) == []
    other_provider = _doc(condition, federated=f"arn:aws:iam::{ACCOUNT}:oidc-provider/other.example")
    assert trust.web_identity_trust_problems(other_provider, infra, HOST) == [
        "no statement trusts Launchpad's OIDC provider"]


def test_problems_never_echo_the_roles_own_values(make_infra):
    """Any tenant can name any account id, so the refusal must not reveal the role's contents."""
    infra = make_infra()
    secretish = "infra:victim-*-9f1c"
    condition = {"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com", f"{HOST}:sub": [secretish]}}
    problems = trust.web_identity_trust_problems(_doc(condition), infra, HOST)
    assert problems and not any("victim" in p for p in problems), problems


# --- callbacks confirm the trust they applied (the script drops ExternalId only on confirmation) -------

def test_refresh_response_confirms_the_applied_trust_mode(make_infra, keyless, sts, monkeypatch):
    monkeypatch.setattr("api.services.onboarding.publish_infrastructure_identity", lambda infra: None)
    infra = make_infra(authenticated=True)
    sts.allow(infra)
    response = _refresh(infra, trust_mode="web_identity")
    assert response.status_code == 201 and response.data["trust_mode"] == "web_identity"


def test_refresh_for_an_unresolved_infrastructure_confirms_nothing(make_infra, keyless, settings):
    """With orgs off, an infra_id that is not the key owner's is still recorded (audit), but nothing was
    applied, so the response carries no trust_mode and the script keeps the ExternalId."""
    from api.models.script_api_key import ScriptApiKey
    from api.models.user import User
    from api.views.script_api_key import infrastructure_policy_refresh_callback

    settings.ORGS_ENABLED = False
    infra = make_infra(authenticated=True)
    stranger = User.objects.create(id=uuid.uuid4(), email=f"s-{uuid.uuid4()}@example.com", user_name="s")
    request = APIRequestFactory().post(
        "/api/v1/infrastructures/policy-refresh/callback/",
        {"infra_id": str(infra.id), "account_id": ACCOUNT, "trust_mode": "web_identity"}, format="json",
        HTTP_X_API_KEY=ScriptApiKey.issue(stranger))
    response = infrastructure_policy_refresh_callback(request)
    assert response.status_code == 201 and "trust_mode" not in response.data
    infra.refresh_from_db()
    assert infra.provider_identity is None


def test_refresh_cannot_switch_an_exited_infrastructure(make_infra, keyless, sts):
    infra = make_infra(authenticated=True)
    infra.exited_at = datetime.now(timezone.utc)
    infra.save(update_fields=["exited_at"])
    sts.allow(infra)
    response = _refresh(infra, trust_mode="web_identity")
    assert response.status_code == 409 and response.data["code"] == "infrastructure_exited"
    assert sts.calls == []


def test_onboarding_response_confirms_the_trust_mode(make_infra, keyless, sts, monkeypatch):
    monkeypatch.setattr("api.cloud_providers.aws.authenticate.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer",
                        SimpleNamespace(publish_infra_created=lambda **kw: None), raising=False)
    infra = make_infra()
    sts.allow(infra)
    response = _onboard(infra, infra.issue_onboarding_token(), trust_mode="web_identity")
    assert response.status_code == 202 and response.data["trust_mode"] == "web_identity"
