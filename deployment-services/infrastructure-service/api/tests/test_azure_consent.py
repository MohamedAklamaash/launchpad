"""Azure consent trust: Launchpad's multi-tenant app, admin consent bound to one infrastructure by a
single-use state, then the script's role assignment. Mock-verified: Entra and ARM are stubbed."""
import base64
import os
import sys
import types
import uuid
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from api.cloud_providers.registry import ADAPTERS, provider_capabilities
from api.tests.test_azure_platform_certificate import PEM, _sealed
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db

SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
OTHER_TENANT = "99999999-2222-4333-8444-555555555555"
PLATFORM_APP = "abcdabcd-1234-4321-8888-0123456789ab"
LEGACY_APP = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
REDIRECT = "https://launchpad.example.test/api/infrastructures/consent/callback"
factory = APIRequestFactory()


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("AZURE_PLATFORM_CLIENT_ID", PLATFORM_APP)
    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", _sealed(PEM))
    settings.AZURE_CONSENT_REDIRECT_URI = REDIRECT
    settings.AZURE_DEFAULT_TRUST_MODE = "consent"
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    settings.DEMO_MODE = True
    yield
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _infra(*, is_mock=False, onboarded=False, compute="aks"):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="azure", compute_type=compute,
        code=SUBSCRIPTION, region="westeurope", organization_id=uuid.uuid4(),
    )
    if is_mock:
        Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
        infra.refresh_from_db()
    if onboarded:
        from api.services.provider_onboarding import seal_provider_credential

        Infrastructure.objects.filter(id=infra.id).update(
            is_cloud_authenticated=True, provider_credential=seal_provider_credential("legacy-secret"),
            provider_identity={"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": LEGACY_APP,
                               "resource_group": "launchpad-acme"},
        )
        infra.refresh_from_db()
    return infra


def _consent_link(infra):
    return ADAPTERS["azure"].onboarding_extras(infra)["consent"]["url"]


def _state(url):
    return parse_qs(urlsplit(url).query)["state"][0]


def _redirect(**params):
    from api.views.infrastructure import infrastructure_consent_callback

    return infrastructure_consent_callback(factory.get("/api/v1/infrastructures/consent/callback/", params))


def _grant(infra, tenant=TENANT):
    return _redirect(state=_state(_consent_link(infra)), admin_consent="True", tenant=tenant)


def _onboard(infra, *, tenant=TENANT, client_id=PLATFORM_APP, credentials=None, trust_mode="consent", mock=False):
    from api.views.infrastructure import infrastructure_onboarding_callback

    token = infra.issue_onboarding_token()
    identity = {"tenant_id": tenant, "subscription_id": SUBSCRIPTION, "client_id": client_id,
                "resource_group": "launchpad-acme", "trust_mode": trust_mode}
    body = {"infra_id": str(infra.id), "onboarding_token": token, "account_id": SUBSCRIPTION,
            "provider": "azure", "identity": identity, "policy_version": 2, "mock": mock}
    if credentials is not None:
        body["credentials"] = credentials
    request = factory.post("/api/v1/infrastructures/onboarding/callback/", body, format="json")
    return infrastructure_onboarding_callback(request)


def _fresh(infra):
    infra.refresh_from_db()
    return infra


def test_consent_link_names_the_platform_app_the_registered_redirect_and_a_fresh_state():
    infra = _infra()
    url = _consent_link(infra)
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == \
        "https://login.microsoftonline.com/organizations/v2.0/adminconsent"
    assert query["client_id"] == [PLATFORM_APP] and query["redirect_uri"] == [REDIRECT]
    infra_id, nonce = _state(url).split(".", 1)
    assert infra_id == str(infra.id) and len(nonce) >= 40
    assert nonce not in str(_fresh(infra).provider_consent)
    assert _state(_consent_link(infra)) != _state(url)


def test_default_trust_mode_follows_the_registry_flag_and_the_platform_app(monkeypatch, settings):
    def default():
        return next(p for p in provider_capabilities() if p["id"] == "azure")["onboarding"]["default_trust_mode"]

    assert default() == "consent"
    settings.AZURE_DEFAULT_TRUST_MODE = "client_secret"
    assert default() == "client_secret"
    assert ADAPTERS["azure"].onboarding_extras(_infra()) == {}
    settings.AZURE_DEFAULT_TRUST_MODE = "consent"
    monkeypatch.delenv("AZURE_PLATFORM_CERTIFICATE")
    assert default() == "client_secret"
    aws = next(p for p in provider_capabilities() if p["id"] == "aws")["onboarding"]
    assert aws["trust_modes"] == ["external_id", "web_identity"] and aws["default_trust_mode"] == "external_id"


def test_create_returns_the_consent_link_once_alongside_the_onboarding_token(monkeypatch):
    from api.services.infrastructure import InfrastructureService

    infra = _infra()
    monkeypatch.setattr("api.services.infrastructure.orgs_enabled", lambda: False)
    with patch.object(InfrastructureService, "__init__", lambda self: None):
        service = InfrastructureService()
        service.repo = MagicMock()
        service.repo.get_by_id.return_value = infra
        with patch("api.services.infrastructure.InfrastructurePermissions.can_update_infrastructure",
                   return_value=True):
            body = service.reissue_onboarding_token(infra.user_id, infra.id)
    assert body["consent"]["client_id"] == PLATFORM_APP
    assert body["provider_consent"]["granted"] is False and "nonce_hash" not in body["provider_consent"]


def test_consent_state_is_single_use_and_bound_to_its_infrastructure():
    infra = _infra()
    state = _state(_consent_link(infra))
    response = _redirect(state=state, admin_consent="True", tenant=TENANT)
    assert response.status_code == 302
    assert response["Location"] == f"https://launchpad.example.test/dashboard/infrastructures/{infra.id}?consent=granted"
    assert ADAPTERS["azure"].consent_status(_fresh(infra)) == {
        "trust_mode": "consent", "granted": True, "tenant_id": TENANT}

    replay = _redirect(state=state, admin_consent="True", tenant=OTHER_TENANT)
    assert replay["Location"].endswith("?consent=invalid")
    assert _fresh(infra).provider_consent["tenant_id"] == TENANT

    other = _infra()
    _consent_link(other)
    forged = _redirect(state=f"{other.id}.{state.split('.', 1)[1]}", admin_consent="True", tenant=OTHER_TENANT)
    assert forged["Location"].endswith("?consent=invalid")
    assert "tenant_id" not in _fresh(other).provider_consent


@pytest.mark.parametrize("state", ["", "garbage", f"{uuid.uuid4()}.nonce"], ids=["empty", "garbage", "unknown-nonce"])
def test_malformed_or_unknown_state_gets_a_fixed_answer(state):
    response = _redirect(state=state, admin_consent="True", tenant=TENANT)
    assert response.status_code == 400 and "invalid or was already used" in response.data["error"]


def test_a_declined_consent_reports_a_code_and_never_reflects_provider_text():
    infra = _infra()
    response = _redirect(state=_state(_consent_link(infra)), error="access_denied",
                         error_description="<script>alert(1)</script>")
    assert response["Location"].endswith("?consent=denied")
    assert "script" not in response["Location"]
    assert ADAPTERS["azure"].consent_status(_fresh(infra))["granted"] is False


def test_an_expired_consent_link_binds_nothing():
    from api.models.infrastructure import Infrastructure

    infra = _infra()
    state = _state(_consent_link(infra))
    record = dict(_fresh(infra).provider_consent, expires_at="2000-01-01T00:00:00+00:00")
    Infrastructure.objects.filter(id=infra.id).update(provider_consent=record)
    assert _redirect(state=state, admin_consent="True", tenant=TENANT)["Location"].endswith("?consent=expired")
    assert "tenant_id" not in _fresh(infra).provider_consent


def test_consent_onboarding_needs_consent_first_and_keeps_the_token():
    infra = _infra()
    response = _onboard(infra)
    assert response.status_code == 409 and response.data["code"] == "consent_required"
    assert _fresh(infra).onboarding_token_used_at is None


def test_consent_onboarding_refuses_a_different_tenant():
    infra = _infra()
    _grant(infra)
    response = _onboard(infra, tenant=OTHER_TENANT)
    assert response.status_code == 403 and response.data["code"] == "consent_tenant_mismatch"
    assert _fresh(infra).is_cloud_authenticated is False


def test_consent_onboarding_stores_no_secret_and_records_the_trust_mode():
    infra = _infra()
    _grant(infra)
    response = _onboard(infra)
    assert response.status_code == 202, response.data
    infra = _fresh(infra)
    assert infra.provider_credential is None and infra.is_cloud_authenticated
    assert infra.provider_identity == {
        "tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": PLATFORM_APP,
        "resource_group": "launchpad-acme", "trust_mode": "consent"}
    assert ADAPTERS["azure"].trust_mode(infra) == "consent"
    assert ADAPTERS["azure"].exit_template(infra) == "exit.consent.json"


@pytest.mark.parametrize("override, error", [
    ({"credentials": {"client_secret": "x"}}, "sends no credentials"),
    ({"client_id": LEGACY_APP}, "not Launchpad's Azure app"),
])
def test_consent_onboarding_rejects_secrets_and_foreign_apps(override, error):
    infra = _infra()
    _grant(infra)
    response = _onboard(infra, **override)
    assert response.status_code == 400 and error in response.data["error"]


def test_consent_onboarding_without_the_platform_app_is_refused(monkeypatch):
    infra = _infra()
    _grant(infra)
    monkeypatch.delenv("AZURE_PLATFORM_CLIENT_ID")
    response = _onboard(infra)
    assert response.status_code == 400 and "no Azure app" in response.data["error"]


def test_mock_infrastructures_skip_the_consent_redirect(monkeypatch):
    monkeypatch.setattr("api.views.aws_availability.is_dev_mode", lambda *_a, **_k: True)
    assert _onboard(_infra(is_mock=True), mock=True).status_code == 202


def test_a_legacy_secret_payload_still_onboards_a_consent_offered_infrastructure():
    infra = _infra()
    _consent_link(infra)
    response = _onboard(infra, client_id=LEGACY_APP, credentials={"client_secret": "s3cret"}, trust_mode=None)
    assert response.status_code == 202, response.data
    assert ADAPTERS["azure"].trust_mode(_fresh(infra)) == "client_secret"


def test_real_mode_proves_the_role_assignment_before_burning_the_token(settings):
    from api.cloud_providers.azure import state_backend

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra()
    _grant(infra)
    with patch.object(state_backend, "verify_resource_group_access",
                      side_effect=state_backend.StateBackendError("cannot read launchpad-acme yet")) as probe:
        response = _onboard(infra)
    assert response.status_code == 409 and response.data["code"] == "consent_access_pending"
    credentials, resource_group = probe.call_args.args
    assert resource_group == "launchpad-acme" and "ARM_OIDC_TOKEN" in credentials
    assert credentials["ARM_TENANT_ID"] == TENANT and probe.call_args.kwargs["infra_id"] == infra.id
    assert _fresh(infra).onboarding_token_used_at is None
    with patch.object(state_backend, "verify_resource_group_access"):
        assert _onboard(infra).status_code == 202


def _refresh(infra, **payload):
    from api.models.script_api_key import ScriptApiKey
    from api.views.script_api_key import infrastructure_policy_refresh_callback

    key = ScriptApiKey.issue(infra.user)
    body = {"infra_id": str(infra.id), "account_id": SUBSCRIPTION, "provider": "azure", "policy_version": 2,
            **payload}
    request = factory.post("/api/v1/infrastructures/policy-refresh/callback/", body, format="json",
                           HTTP_X_API_KEY=key)
    return infrastructure_policy_refresh_callback(request)


def test_refresh_in_consent_mode_migrates_a_secret_infrastructure(settings):
    settings.ORGS_ENABLED = False
    infra = _infra(onboarded=True)
    response = _refresh(infra, trust_mode="consent", tenant_id=TENANT)
    assert response.status_code == 201, response.data
    infra = _fresh(infra)
    assert infra.provider_credential is None
    assert infra.provider_identity["trust_mode"] == "consent" and infra.provider_identity["client_id"] == PLATFORM_APP
    assert "ARM_OIDC_TOKEN" in ADAPTERS["azure"].provisioning_credentials(infra)


def test_refresh_migration_refuses_another_tenant(settings):
    settings.ORGS_ENABLED = False
    infra = _infra(onboarded=True)
    response = _refresh(infra, trust_mode="consent", tenant_id=OTHER_TENANT)
    assert response.status_code == 403
    assert _fresh(infra).provider_credential is not None


def test_a_plain_refresh_leaves_a_secret_infrastructure_alone(settings):
    settings.ORGS_ENABLED = False
    infra = _infra(onboarded=True)
    assert _refresh(infra).status_code == 201
    assert ADAPTERS["azure"].trust_mode(_fresh(infra)) == "client_secret"


def test_a_secret_mode_refresh_on_a_consent_infrastructure_is_refused(settings):
    settings.ORGS_ENABLED = False
    infra = _infra()
    _grant(infra)
    assert _onboard(infra).status_code == 202
    response = _refresh(_fresh(infra))
    assert response.status_code == 409 and response.data["code"] == "trust_mode_mismatch"
    assert _refresh(_fresh(infra), trust_mode="consent", tenant_id=TENANT).status_code == 201


class FakeArm:
    """Entra token endpoint plus ARM resource-group reads; `tags` is what the group carries."""

    def __init__(self, tags):
        self.tags = tags
        self.reads = []

    def post(self, url, data, timeout):
        from types import SimpleNamespace

        return SimpleNamespace(status_code=200, json=lambda: {"access_token": "tok"})

    def get(self, url, params, headers, timeout):
        from types import SimpleNamespace

        self.reads.append(url)
        return SimpleNamespace(status_code=200, json=lambda: {"name": "launchpad-acme", "tags": self.tags})


def _with_arm(arm):
    from api.cloud_providers.azure import state_backend

    real = state_backend.verify_resource_group_access
    return patch.object(state_backend, "verify_resource_group_access",
                        side_effect=lambda *a, **k: real(*a, session=arm, **k))


def test_a_forged_consent_cannot_reach_another_customers_resource_group(settings):
    """The owner can call the consent redirect with any tenant, and Launchpad's shared app can read every
    consented customer's group. Only the customer-written tag for this infrastructure lets it in."""
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    attacker = _infra()
    victim_tag = {"launchpad-infra-0193a5b2-7c41-7d3e-9f00-112233445566": "consent"}
    assert _grant(attacker, tenant=TENANT)["Location"].endswith("?consent=granted")
    with _with_arm(FakeArm(victim_tag)):
        response = _onboard(attacker)
    assert response.status_code == 409 and "not tagged for this infrastructure" in response.data["error"]
    assert _fresh(attacker).onboarding_token_used_at is None
    with _with_arm(FakeArm({f"launchpad-infra-{attacker.id}": "consent"})):
        assert _onboard(attacker).status_code == 202


def test_no_real_use_of_the_shared_app_without_the_tag(settings):
    """Apply, destroy, cluster access and runtime tokens all get credentials from provisioning_credentials."""
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.models.infrastructure import Infrastructure

    infra = _infra()
    _grant(infra)
    assert _onboard(infra).status_code == 202
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _fresh(infra)
    adapter = ADAPTERS["azure"]
    with _with_arm(FakeArm({})), pytest.raises(ProvisioningUnavailable, match="not tagged"):
        adapter.provisioning_credentials(infra)
    with _with_arm(FakeArm({})), pytest.raises(ProvisioningUnavailable, match="not tagged"):
        adapter.runtime_token(infra, "arm")

    arm = FakeArm({f"launchpad-infra-{infra.id}": "consent"})
    with _with_arm(arm):
        adapter.provisioning_credentials(infra)
        adapter.provisioning_credentials(_fresh(infra))
    assert len(arm.reads) == 1, "a fresh verification is reused"
    record = dict(_fresh(infra).provider_consent, tag_verified_at="2000-01-01T00:00:00+00:00")
    Infrastructure.objects.filter(id=infra.id).update(provider_consent=record)
    with _with_arm(FakeArm({})), pytest.raises(ProvisioningUnavailable):
        adapter.provisioning_credentials(_fresh(infra))


def test_migrating_a_secret_infrastructure_needs_the_tag_when_real(settings):
    settings.ORGS_ENABLED = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra(onboarded=True)
    with _with_arm(FakeArm({})):
        response = _refresh(infra, trust_mode="consent", tenant_id=TENANT)
    assert response.status_code == 409 and response.data["code"] == "consent_access_pending"
    assert ADAPTERS["azure"].trust_mode(_fresh(infra)) == "client_secret"


def test_switching_before_onboarding_is_refused_not_a_crash(settings):
    settings.ORGS_ENABLED = False
    infra = _infra()
    response = _refresh(infra, trust_mode="consent")
    assert response.status_code == 409 and response.data["code"] == "not_onboarded"
