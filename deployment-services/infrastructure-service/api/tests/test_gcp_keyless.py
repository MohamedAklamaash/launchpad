"""Google Cloud keyless trust (Workload Identity Federation): golden STS and impersonation requests,
the pool trust check, onboarding, Terraform sessions and GKE access. Mock-verified: Google's endpoints
are stubbed; the tokens Launchpad signs are real and verified the way STS would."""
import base64
import json
import os
import sys
import types
import urllib.request
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
import requests
from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.gcp import federation, policy_data
from api.cloud_providers.registry import ADAPTERS, provider_capabilities
from api.services import oidc_issuer
from api.tests.test_oidc_issuer import _pem
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db

ISSUER = "https://launchpad.example.test"
PROJECT = "acme-prod-123"
NUMBER = "123456789012"
DEPLOYER = f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"
SIGNING_PEM = _pem()
factory = APIRequestFactory()


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    from api.services.provider_onboarding import _credential_keys
    from shared.crypto.github_token import seal

    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", seal(SIGNING_PEM, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD))
    oidc_issuer._load_keys.cache_clear()
    federation.CACHE.clear()
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    settings.DEMO_MODE = True
    yield
    oidc_issuer._load_keys.cache_clear()
    federation.CACHE.clear()
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _infra(*, compute="gke_autopilot", keyless=False):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="gcp", compute_type=compute,
        max_cpu=4, max_memory=8, code=PROJECT, region="us-central1", organization_id=uuid.uuid4(),
    )
    if keyless:
        Infrastructure.objects.filter(id=infra.id).update(is_cloud_authenticated=True, provider_identity=_identity(infra))
        infra.refresh_from_db()
    return infra


def _identity(infra, **overrides):
    return {
        "project_id": PROJECT, "project_number": NUMBER, "service_account_email": DEPLOYER,
        "trust_mode": "web_identity", "workload_identity_provider": federation.provider_name(NUMBER, infra.id),
        "state_bucket": policy_data.state_bucket(PROJECT), **overrides,
    }


def _onboard(infra, identity, mock=False, credentials=None):
    from api.views.infrastructure import infrastructure_onboarding_callback

    body = {"infra_id": str(infra.id), "onboarding_token": infra.issue_onboarding_token(), "account_id": PROJECT,
            "provider": "gcp", "identity": identity, "policy_version": 4, "mock": mock}
    if credentials is not None:
        body["credentials"] = credentials
    return infrastructure_onboarding_callback(
        factory.post("/api/v1/infrastructures/onboarding/callback/", body, format="json"))


def _claims(token, audience):
    public = oidc_issuer.signing_keys()[0].private_key.public_key()
    return jwt.decode(token, public, algorithms=["RS256"], audience=audience, issuer=ISSUER)


def _provider(infra_id, *, condition=None, audiences=None, issuer=ISSUER, **extra):
    name = federation.provider_name(NUMBER, infra_id)
    return {"name": name, "state": "ACTIVE", "attributeMapping": {"google.subject": "assertion.sub"},
            "attributeCondition": policy_data.attribute_condition(infra_id) if condition is None else condition,
            "oidc": {"issuerUri": issuer,
                     "allowedAudiences": [f"//iam.googleapis.com/{name}"] if audiences is None else audiences},
            **extra}


class FakeGoogle:
    """STS, IAM Credentials and the IAM pool listing, recording every request."""

    RequestException = requests.RequestException

    def __init__(self, providers=None, *, sts_status=200, impersonate_status=200, bucket_owner=NUMBER, page_size=None):
        self.providers = providers
        self.bucket_owner, self.page_size = bucket_owner, page_size
        self.sts_status, self.impersonate_status = sts_status, impersonate_status
        self.posts, self.gets = [], []
        self.issued = 0

    def post(self, url, json, headers, timeout):
        self.posts.append((url, json, headers))
        if url == federation.sts_url():
            return SimpleNamespace(status_code=self.sts_status, json=lambda: {"access_token": "federated-token"})
        self.issued += 1
        token = f"deployer-token-{self.issued}"
        return SimpleNamespace(status_code=self.impersonate_status, json=lambda: {"accessToken": token})

    def get(self, url, headers, timeout, params=None):
        self.gets.append((url, headers))
        if url.startswith("https://storage.googleapis.com/"):
            return SimpleNamespace(status_code=200, json=lambda: {"name": url.rsplit("/", 1)[-1],
                                                                  "projectNumber": self.bucket_owner})
        providers = self.providers or []
        if not self.page_size:
            return SimpleNamespace(status_code=200, json=lambda: {"workloadIdentityPoolProviders": providers})
        start = int((params or {}).get("pageToken") or 0)
        page = {"workloadIdentityPoolProviders": providers[start:start + self.page_size]}
        if start + self.page_size < len(providers):
            page["nextPageToken"] = str(start + self.page_size)
        return SimpleNamespace(status_code=200, json=lambda: page)


@pytest.fixture
def google(monkeypatch):
    def install(infra_ids, **kwargs):
        fake = FakeGoogle([_provider(i) for i in infra_ids], **kwargs)
        monkeypatch.setattr(federation, "requests", fake)
        return fake
    return install


def test_names_are_derived_from_full_ids_never_a_uuid_prefix():
    infra_id = "0193a5b2-7c41-7d3e-9f00-112233445566"
    pid = policy_data.provider_id(infra_id)
    assert pid.startswith("lp-") and len(pid) == 27 and "0193a5b2" not in pid
    assert federation.audience(NUMBER, infra_id) == (
        f"//iam.googleapis.com/projects/{NUMBER}/locations/global/workloadIdentityPools/launchpad/providers/{pid}")
    assert federation.principal(NUMBER, infra_id) == (
        f"principal://iam.googleapis.com/projects/{NUMBER}/locations/global/workloadIdentityPools/launchpad/subject/infra:{infra_id}")
    assert policy_data.attribute_condition(infra_id) == f"assertion.sub == 'infra:{infra_id}'"
    assert policy_data.state_bucket(PROJECT) == ADAPTERS["gcp"].terraform_identity(SimpleNamespace(code=PROJECT))["state_bucket"]


def test_golden_token_exchange_and_impersonation(google):
    infra = _infra(keyless=True)
    fake = google([infra.id])
    credentials = ADAPTERS["gcp"].provisioning_credentials(infra)
    assert credentials == {"GOOGLE_OAUTH_ACCESS_TOKEN": "deployer-token-1"}

    (sts_url, sts_body, sts_headers), (imp_url, imp_body, imp_headers) = fake.posts
    audience = federation.audience(NUMBER, infra.id)
    assert sts_url == "https://sts.googleapis.com/v1/token" and sts_headers == {}
    assert {k: v for k, v in sts_body.items() if k != "subjectToken"} == {
        "grantType": "urn:ietf:params:oauth:grant-type:token-exchange",
        "audience": audience,
        "scope": "https://www.googleapis.com/auth/cloud-platform",
        "requestedTokenType": "urn:ietf:params:oauth:token-type:access_token",
        "subjectTokenType": "urn:ietf:params:oauth:token-type:jwt",
    }
    claims = _claims(sts_body["subjectToken"], audience)
    assert claims["sub"] == f"infra:{infra.id}" and claims["exp"] - claims["iat"] == oidc_issuer.TOKEN_TTL_SECONDS
    assert imp_url == f"https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{DEPLOYER}:generateAccessToken"
    assert imp_body == {"scope": ["https://www.googleapis.com/auth/cloud-platform"], "lifetime": "3600s"}
    assert imp_headers == {"Authorization": "Bearer federated-token"}
    (pool_url, pool_headers), = fake.gets
    assert pool_url == f"https://iam.googleapis.com/v1/projects/{NUMBER}/locations/global/workloadIdentityPools/launchpad/providers"
    assert pool_headers == {"Authorization": "Bearer deployer-token-1"}


def test_deployer_tokens_are_cached_until_near_expiry():
    clock = [1000.0]
    cache = federation.TokenCache(clock=lambda: clock[0])
    infra_id = str(uuid.uuid4())
    fake = FakeGoogle([_provider(infra_id)])
    first = cache.get(infra_id, NUMBER, DEPLOYER, session=fake)
    assert cache.get(infra_id, NUMBER, DEPLOYER, session=fake) is first and fake.issued == 1
    clock[0] += federation.ACCESS_TOKEN_LIFETIME_SECONDS - federation.REFRESH_MARGIN_SECONDS + 1
    assert cache.get(infra_id, NUMBER, DEPLOYER, session=fake).token == "deployer-token-2"
    assert len(fake.gets) == 2, "every fresh token re-checks the pool"


ME = "0193a5b2-7c41-7d3e-9f00-112233445566"
OTHER = "0193a5b2-7c41-7d3e-9f00-998877665544"


@pytest.mark.parametrize("providers, problem", [
    ([_provider(ME)], None),
    ([_provider(ME), _provider(OTHER)], None),
    ([_provider(ME), _provider(OTHER, issuer="https://token.actions.githubusercontent.com", condition="true")], None),
    ([_provider(ME), _provider(OTHER, condition="true", disabled=True)], None),
    ([_provider(ME), _provider(OTHER, condition="true", state="DELETED")], None),
    ([_provider(ME, condition="assertion.sub.startsWith('infra:')")], "without pinning"),
    ([_provider(ME, condition="")], "without pinning"),
    ([_provider(ME, condition=f"assertion.sub == 'infra:{ME}' || true")], "without pinning"),
    ([_provider(ME), _provider(OTHER, condition="true")], "without pinning"),
    ([_provider(ME, condition=f"assertion.sub == 'infra:{OTHER}'")], f"does not pin infra:{ME}"),
    ([_provider(ME, audiences=["sts.amazonaws.com"])], "audiences other than its own"),
    ([_provider(ME, attributeMapping={"google.subject": "'infra:" + OTHER + "'"})], "maps google.subject"),
    ([_provider(ME, attributeMapping={"google.subject": "assertion.sub", "attribute.x": "assertion.x"})],
     "maps google.subject"),
    ([_provider(OTHER)], "missing or disabled"),
    ([_provider(ME, disabled=True)], "missing or disabled"),
])
def test_the_pool_must_pin_one_infrastructure_per_provider(providers, problem):
    problems = federation.trust_problems(providers, ME, ISSUER)
    if problem is None:
        assert problems == []
    else:
        assert any(problem in p for p in problems), problems


def test_a_broad_pool_is_refused_without_echoing_its_contents(monkeypatch):
    infra = _infra(keyless=True)
    fake = FakeGoogle([_provider(infra.id), _provider(OTHER, condition="assertion.sub == assertion.sub")])
    monkeypatch.setattr(federation, "requests", fake)
    with pytest.raises(ProvisioningUnavailable) as refused:
        ADAPTERS["gcp"].provisioning_credentials(infra)
    assert "refuses this workload identity pool" in str(refused.value)
    assert "assertion.sub == assertion.sub" not in str(refused.value)


@pytest.mark.parametrize("fake_kwargs, expected", [
    ({"sts_status": 400}, "The Google token exchange (workload identity provider) failed (HTTP 400)"),
    ({"impersonate_status": 403}, f"Impersonating {DEPLOYER} failed (HTTP 403)"),
])
def test_exchange_failures_name_the_step_and_survive_log_redaction(monkeypatch, fake_kwargs, expected):
    from api.services.log_redaction import redact_provisioning_text

    infra = _infra(keyless=True)
    monkeypatch.setattr(federation, "requests", FakeGoogle([_provider(infra.id)], **fake_kwargs))
    with pytest.raises(ProvisioningUnavailable) as failed:
        ADAPTERS["gcp"].provisioning_credentials(infra)
    assert str(failed.value) == expected
    assert redact_provisioning_text(expected).text == expected


@pytest.mark.parametrize("message", [
    ("Launchpad refuses this workload identity pool: provider lp-abc trusts Launchpad without pinning assertion.sub "
     "to one infrastructure. Re-run the setup command from the dashboard."),
    "Reading the workload identity pool failed (HTTP 403)",
    "Reading the GKE cluster failed (HTTP 404)",
])
def test_every_gcp_message_survives_log_redaction(message):
    from api.services.log_redaction import redact_provisioning_text
    from api.services.provisioning_messages import (
        GCP_NEVER_CONNECTED,
        GCP_NO_CREDENTIAL,
        GCP_NO_STATE_BUCKET,
    )

    for text in (message, GCP_NEVER_CONNECTED, GCP_NO_CREDENTIAL, GCP_NO_STATE_BUCKET):
        assert redact_provisioning_text(text).text == text


def test_a_never_connected_infrastructure_is_not_told_to_refresh():
    """Real run (lp-real-e2e): the Delete-everything dry run on a GCP infrastructure whose setup command
    never ran answered 'connected before keyless access ... run the Refresh policy command'. Nothing was
    ever connected, so there is nothing to refresh."""
    infra = _infra()
    assert not infra.is_cloud_authenticated
    with pytest.raises(ProvisioningUnavailable, match="never connected") as failed:
        ADAPTERS["gcp"].provisioning_credentials(infra)
    assert "Refresh" not in str(failed.value)


def test_an_infrastructure_connected_before_keyless_access_is_told_to_rerun():
    from api.models.infrastructure import Infrastructure

    infra = _infra()
    Infrastructure.objects.filter(id=infra.id).update(
        is_cloud_authenticated=True, provider_identity={"project_id": PROJECT, "service_account_email": DEPLOYER})
    infra.refresh_from_db()
    with pytest.raises(ProvisioningUnavailable, match="before keyless access"):
        ADAPTERS["gcp"].provisioning_credentials(infra)


def test_capabilities_offer_keyless_once_the_issuer_is_configured(monkeypatch):
    def default():
        return next(p for p in provider_capabilities() if p["id"] == "gcp")["onboarding"]["default_trust_mode"]

    assert default() == "web_identity"
    infra = _infra()
    assert ADAPTERS["gcp"].trust_status(infra) == {
        "mode": "none", "default_mode": "web_identity", "issuer": ISSUER, "subject": f"infra:{infra.id}"}
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS")
    assert default() is None


def test_keyless_onboarding_in_demo_records_the_binding_and_stores_nothing():
    infra = _infra()
    response = _onboard(infra, _identity(infra))
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.provider_credential is None
    assert infra.provider_identity["trust_mode"] == "web_identity"
    assert infra.provider_identity["workload_identity_provider"] == federation.provider_name(NUMBER, infra.id)


@pytest.mark.parametrize("override, error", [
    ({"workload_identity_provider": "projects/1/locations/global/workloadIdentityPools/launchpad/providers/lp-x"},
     "not this infrastructure's provider"),
    ({"state_bucket": "someone-elses-bucket"}, "not this project's Terraform state bucket"),
    ({"project_number": None}, "project_number is required"),
])
def test_keyless_onboarding_checks_the_reported_names(override, error):
    infra = _infra()
    response = _onboard(infra, _identity(infra, **override))
    assert response.status_code == 400 and error in response.data["error"]
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


def test_onboarding_sends_no_credentials():
    infra = _infra()
    response = _onboard(infra, _identity(infra), credentials={"key": "x"})
    assert response.status_code == 400 and "no credentials" in response.data["error"]


def test_real_mode_refuses_the_old_key_free_service_account_payload(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    infra = _infra()
    identity = {"project_id": PROJECT, "project_number": NUMBER, "service_account_email": DEPLOYER}
    response = _onboard(infra, identity)
    assert response.status_code == 400 and "keyless access" in response.data["error"]


def test_real_mode_proves_the_exchange_before_burning_the_token(settings, monkeypatch):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    infra = _infra()
    monkeypatch.setattr(federation, "requests", FakeGoogle([_provider(infra.id)], sts_status=400))
    response = _onboard(infra, _identity(infra))
    assert response.status_code == 409 and response.data["code"] == "federation_pending"
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None
    monkeypatch.setattr(federation, "requests", FakeGoogle([_provider(infra.id)]))
    assert _onboard(infra, _identity(infra)).status_code == 202


def _fetch(url, bearer):
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def test_terraform_runs_get_a_refreshing_external_account_credential(google):
    infra = _infra(keyless=True)
    google([infra.id])
    adapter = ADAPTERS["gcp"]
    credentials = adapter.provisioning_credentials(infra)
    with adapter.terraform_session(infra, credentials) as env:
        assert "GOOGLE_OAUTH_ACCESS_TOKEN" not in env, "a static token would win over the refreshing credential"
        path = env["GOOGLE_APPLICATION_CREDENTIALS"]
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
        with open(path) as f:
            config = json.load(f)
        audience = federation.audience(NUMBER, infra.id)
        assert config["type"] == "external_account" and config["audience"] == audience
        assert config["token_url"] == "https://sts.googleapis.com/v1/token"
        assert config["service_account_impersonation_url"].endswith(f"/serviceAccounts/{DEPLOYER}:generateAccessToken")
        source = config["credential_source"]
        assert source["format"] == {"type": "json", "subject_token_field_name": "value"}
        bearer = source["headers"]["Authorization"].removeprefix("Bearer ")
        assert env["GOOGLE_EXTERNAL_ACCOUNT_BEARER"] == bearer, "the bearer is an env value, so logs redact it"
        assert _claims(_fetch(source["url"], bearer)["value"], audience)["sub"] == f"infra:{infra.id}"
        assert "private_key" not in json.dumps(config)
    assert not os.path.exists(path)


def test_the_state_bucket_is_checked_not_created(monkeypatch):

    infra = _infra(keyless=True)
    adapter = ADAPTERS["gcp"]
    fake = FakeGoogle([])
    monkeypatch.setattr(federation, "requests", fake)
    adapter.ensure_state_backend(infra, {"GOOGLE_OAUTH_ACCESS_TOKEN": "t"})
    assert fake.gets == [(f"https://storage.googleapis.com/storage/v1/b/{policy_data.state_bucket(PROJECT)}",
                          {"Authorization": "Bearer t"})]
    assert fake.posts == [], "Launchpad never creates the bucket"


@pytest.mark.parametrize("owner", ["999999999999", None])
def test_a_look_alike_state_bucket_in_another_project_is_refused(monkeypatch, owner):
    """Bucket names are global and derived from the project id: an attacker can create one with the
    right name in their own project. State must never be written there."""
    from api.services.provisioning_messages import GCP_NO_STATE_BUCKET

    infra = _infra(keyless=True)
    monkeypatch.setattr(federation, "requests", FakeGoogle([], bucket_owner=owner))
    with pytest.raises(ProvisioningUnavailable) as refused:
        ADAPTERS["gcp"].ensure_state_backend(infra, {"GOOGLE_OAUTH_ACCESS_TOKEN": "t"})
    assert str(refused.value) == GCP_NO_STATE_BUCKET


def test_real_onboarding_refuses_a_state_bucket_owned_by_another_project(settings, monkeypatch):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    infra = _infra()
    monkeypatch.setattr(federation, "requests", FakeGoogle([_provider(infra.id)], bucket_owner="999999999999"))
    response = _onboard(infra, _identity(infra))
    assert response.status_code == 409 and response.data["code"] == "state_bucket_unverified"
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


def test_the_whole_pool_is_read_across_pages():
    infra_id = str(uuid.uuid4())
    others = [_provider(str(uuid.uuid4())) for _ in range(4)]
    broad = _provider(str(uuid.uuid4()), condition="true")
    fake = FakeGoogle(others + [broad, _provider(infra_id)], page_size=2)
    with pytest.raises(federation.FederationError, match="without pinning"):
        federation.TokenCache().get(infra_id, NUMBER, DEPLOYER, session=fake)
    assert len([g for g in fake.gets if "/providers" in g[0]]) == 3


def test_onboarding_accepts_only_launchpad_deployer():
    infra = _infra()
    other = f"some-admin@{PROJECT}.iam.gserviceaccount.com"
    response = _onboard(infra, _identity(infra, service_account_email=other))
    assert response.status_code == 400 and "launchpad-deployer" in response.data["error"]


def test_gke_cluster_access_reads_endpoint_and_ca_and_bears_the_deployer_token(google, monkeypatch):
    infra = _infra(keyless=True)
    google([infra.id])
    cluster = f"projects/{PROJECT}/locations/us-central1/clusters/lp-abc"
    seen = []

    def get(url, headers, timeout):
        seen.append((url, headers))
        return SimpleNamespace(status_code=200, json=lambda: {
            "endpoint": "34.1.2.3", "masterAuth": {"clusterCaCertificate": "Q0EtREFUQQ=="}})

    monkeypatch.setattr(requests, "get", get)
    access = ADAPTERS["gcp"].cluster_access(infra, SimpleNamespace(cluster_arn=cluster))
    assert seen == [(f"https://container.googleapis.com/v1/{cluster}", {"Authorization": "Bearer deployer-token-1"})]
    assert access["endpoint"] == "https://34.1.2.3" and access["ca_data"] == "Q0EtREFUQQ=="
    assert access["token"] == "deployer-token-1" and access["expires_at"] > 0


@pytest.mark.parametrize("cluster", [
    "projects/someone-else-1/locations/us-central1/clusters/lp-abc",
    "projects/acme-prod-123/locations/us-central1/clusters/lp-abc/../../x",
    "",
])
def test_gke_access_refuses_a_cluster_outside_the_project(cluster):
    infra = _infra(keyless=True)
    with pytest.raises(ProvisioningUnavailable, match="not inside"):
        ADAPTERS["gcp"].cluster_access(infra, SimpleNamespace(cluster_arn=cluster))


def test_runtime_tokens_are_the_deployer_token(google):
    infra = _infra(keyless=True)
    google([infra.id])
    assert ADAPTERS["gcp"].runtime_token(infra, "run") == "deployer-token-1"


def _refresh(infra, **payload):
    from api.models.script_api_key import ScriptApiKey
    from api.views.script_api_key import infrastructure_policy_refresh_callback

    key = ScriptApiKey.issue(infra.user)
    body = {"infra_id": str(infra.id), "account_id": PROJECT, "provider": "gcp", "policy_version": 4, **payload}
    return infrastructure_policy_refresh_callback(factory.post(
        "/api/v1/infrastructures/policy-refresh/callback/", body, format="json", HTTP_X_API_KEY=key))


def _pre_keyless(infra):
    from api.models.infrastructure import Infrastructure

    Infrastructure.objects.filter(id=infra.id).update(
        is_cloud_authenticated=True,
        provider_identity={"project_id": PROJECT, "project_number": NUMBER, "service_account_email": DEPLOYER})
    infra.refresh_from_db()
    return infra


def test_refresh_moves_an_infrastructure_connected_before_keyless_access(settings, monkeypatch):
    settings.ORGS_ENABLED = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    infra = _pre_keyless(_infra())
    monkeypatch.setattr(federation, "requests", FakeGoogle([_provider(infra.id)], sts_status=400))
    response = _refresh(infra, trust_mode="web_identity", project_number=NUMBER)
    assert response.status_code == 409 and response.data["code"] == "federation_pending"
    infra.refresh_from_db()
    assert "trust_mode" not in infra.provider_identity
    monkeypatch.setattr(federation, "requests", FakeGoogle([_provider(infra.id)]))
    assert _refresh(infra, trust_mode="web_identity", project_number=NUMBER).status_code == 201
    infra.refresh_from_db()
    assert infra.provider_identity == _identity(infra)


def test_refresh_migration_refuses_another_project_number(settings):
    settings.ORGS_ENABLED = False
    infra = _pre_keyless(_infra())
    response = _refresh(infra, trust_mode="web_identity", project_number="999")
    assert response.status_code == 403


def test_a_refresh_without_keyless_access_leaves_the_identity_alone(settings):
    settings.ORGS_ENABLED = False
    infra = _pre_keyless(_infra())
    assert _refresh(infra, trust_mode="none", project_number=NUMBER).status_code == 201
    infra.refresh_from_db()
    assert "trust_mode" not in infra.provider_identity
