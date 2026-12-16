"""Azure keyless trust: the customer's app registration holds a federated identity credential for
Launchpad's OIDC issuer (subject infra:<id>, audience api://AzureADTokenExchange). Nothing is stored.
Mock-verified: Entra and ARM are stubbed, the tokens are real and verified here."""
import base64
import json
import os
import urllib.error
import urllib.request
from unittest.mock import patch

import jwt
import pytest
from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.registry import ADAPTERS, provider_capabilities
from api.services import oidc_issuer
from api.tests.test_azure_consent import (
    LEGACY_APP,
    PLATFORM_APP,
    SUBSCRIPTION,
    TENANT,
    _fresh,
    _infra,
    _onboard,
    _refresh,
)
from api.tests.test_azure_platform_certificate import PEM
from api.tests.test_azure_platform_certificate import _sealed as _sealed_certificate
from api.tests.test_oidc_issuer import _pem

pytestmark = pytest.mark.django_db

ISSUER = "https://launchpad.example.test"
AUDIENCE = "api://AzureADTokenExchange"
CUSTOMER_APP = "c0ffee00-1234-4321-8888-0123456789ab"
SIGNING_PEM = _pem()


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    import sys
    import types
    from unittest.mock import MagicMock

    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("AZURE_PLATFORM_CLIENT_ID", PLATFORM_APP)
    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", _sealed_certificate(PEM))
    _configure_issuer(monkeypatch)
    settings.AZURE_CONSENT_REDIRECT_URI = "https://launchpad.example.test/api/infrastructures/consent/callback"
    settings.AZURE_DEFAULT_TRUST_MODE = "web_identity"
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    settings.DEMO_MODE = True
    settings.ORGS_ENABLED = False
    yield
    oidc_issuer._load_keys.cache_clear()
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _configure_issuer(monkeypatch):
    from api.services.provider_onboarding import _credential_keys
    from shared.crypto.github_token import seal

    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", seal(SIGNING_PEM, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD))
    oidc_issuer._load_keys.cache_clear()


def _claims(token):
    public = oidc_issuer.signing_keys()[0].private_key.public_key()
    return jwt.decode(token, public, algorithms=["RS256"], audience=AUDIENCE, issuer=ISSUER)


def _default():
    return next(p for p in provider_capabilities() if p["id"] == "azure")["onboarding"]["default_trust_mode"]


def _onboard_keyless(infra, **kwargs):
    return _onboard(infra, client_id=CUSTOMER_APP, trust_mode="web_identity", **kwargs)


def _keyless_infra(**kwargs):
    from api.models.infrastructure import Infrastructure

    infra = _infra(**kwargs)
    Infrastructure.objects.filter(id=infra.id).update(
        is_cloud_authenticated=True,
        provider_identity={"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CUSTOMER_APP,
                           "resource_group": "launchpad-acme", "trust_mode": "web_identity"},
    )
    return _fresh(infra)


def test_new_infrastructures_default_to_keyless_once_the_issuer_is_configured(monkeypatch, settings):
    assert _default() == "web_identity"
    azure = next(p for p in provider_capabilities() if p["id"] == "azure")["onboarding"]
    assert azure["trust_modes"] == ["web_identity", "consent", "client_secret"]
    settings.AZURE_DEFAULT_TRUST_MODE = "consent"
    assert _default() == "consent"
    settings.AZURE_DEFAULT_TRUST_MODE = "web_identity"
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS")
    assert _default() == "consent", "without the issuer, the platform app is the next keyless option"
    monkeypatch.delenv("AZURE_PLATFORM_CERTIFICATE")
    assert _default() == "client_secret"


def test_trust_status_tells_the_dashboard_what_the_script_must_trust():
    infra = _infra()
    status = ADAPTERS["azure"].trust_status(infra)
    assert status == {"mode": "client_secret", "default_mode": "web_identity", "issuer": ISSUER,
                      "audience": AUDIENCE, "subject": f"infra:{infra.id}"}
    assert ADAPTERS["azure"].onboarding_extras(infra) == {}, "no consent link in keyless mode"


def test_keyless_onboarding_stores_no_secret_and_records_the_customer_app():
    infra = _infra()
    response = _onboard_keyless(infra)
    assert response.status_code == 202, response.data
    infra = _fresh(infra)
    assert infra.provider_credential is None
    assert infra.provider_identity["trust_mode"] == "web_identity"
    assert infra.provider_identity["client_id"] == CUSTOMER_APP


@pytest.mark.parametrize("override", [{"credentials": {"client_secret": "x"}}])
def test_keyless_onboarding_rejects_a_secret(override):
    infra = _infra()
    response = _onboard_keyless(infra, **override)
    assert response.status_code == 400 and "no credentials" in response.data["error"]
    assert _fresh(infra).onboarding_token_used_at is None


def test_keyless_onboarding_without_an_issuer_is_refused(monkeypatch):
    monkeypatch.delenv("LAUNCHPAD_OIDC_ISSUER")
    infra = _infra()
    response = _onboard_keyless(infra)
    assert response.status_code == 400 and "OIDC issuer" in response.data["error"]


def test_real_mode_proves_the_federated_credential_before_burning_the_token(settings):
    from api.cloud_providers.azure import state_backend

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra()
    with patch.object(state_backend, "verify_resource_group_access",
                      side_effect=state_backend.StateBackendError("sign-in failed (HTTP 400)")) as probe:
        response = _onboard_keyless(infra)
    assert response.status_code == 409 and response.data["code"] == "federation_pending"
    assert response.data["retry_after_seconds"] == 30
    assert _fresh(infra).onboarding_token_used_at is None
    credentials, resource_group = probe.call_args.args
    assert resource_group == "launchpad-acme" and probe.call_args.kwargs["require_tag"] is False
    assert credentials["ARM_CLIENT_ID"] == CUSTOMER_APP and credentials["ARM_TENANT_ID"] == TENANT
    assert _claims(credentials["ARM_OIDC_TOKEN"])["sub"] == f"infra:{infra.id}"
    with patch.object(state_backend, "verify_resource_group_access"):
        assert _onboard_keyless(infra).status_code == 202


class FakeEntra:
    """Entra's token endpoint: records the client assertion it was given."""

    def __init__(self):
        self.forms = []

    def post(self, url, data, timeout):
        from types import SimpleNamespace

        self.forms.append((url, data))
        return SimpleNamespace(status_code=200, json=lambda: {"access_token": "arm-token"})

    def get(self, url, params, headers, timeout):
        from types import SimpleNamespace

        return SimpleNamespace(status_code=200, json=lambda: {"name": "launchpad-acme", "tags": {}})


def test_the_token_exchange_request_is_a_client_assertion_for_the_customers_app(settings):
    from api.cloud_providers.azure import state_backend

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra()
    entra = FakeEntra()
    real = state_backend.verify_resource_group_access
    with patch.object(state_backend, "verify_resource_group_access",
                      side_effect=lambda *a, **k: real(*a, session=entra, **k)):
        assert _onboard_keyless(infra).status_code == 202
    url, form = entra.forms[0]
    assert url == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert form["grant_type"] == "client_credentials" and form["client_id"] == CUSTOMER_APP
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    assert "client_secret" not in form
    claims = _claims(form["client_assertion"])
    assert claims["sub"] == f"infra:{infra.id}" and claims["exp"] - claims["iat"] == oidc_issuer.TOKEN_TTL_SECONDS


def test_provisioning_credentials_mint_a_fresh_token_and_store_nothing():
    infra = _keyless_infra()
    credentials = ADAPTERS["azure"].provisioning_credentials(infra)
    assert credentials["ARM_CLIENT_ID"] == CUSTOMER_APP and credentials["ARM_USE_OIDC"] == "true"
    assert "ARM_CLIENT_SECRET" not in credentials
    assert _claims(credentials["ARM_OIDC_TOKEN"])["sub"] == f"infra:{infra.id}"
    assert _fresh(infra).provider_credential is None


def test_without_the_issuer_provisioning_fails_with_a_known_message(monkeypatch):
    from api.services.provisioning_messages import NO_OIDC_ISSUER

    infra = _keyless_infra()
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS")
    with pytest.raises(ProvisioningUnavailable, match="OIDC issuer"):
        ADAPTERS["azure"].provisioning_credentials(infra)
    assert "LAUNCHPAD_OIDC_ISSUER" in NO_OIDC_ISSUER


def _fetch(url, bearer):
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"} if bearer else {})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def test_a_terraform_run_reads_fresh_tokens_from_a_loopback_endpoint():
    adapter = ADAPTERS["azure"]
    infra = _keyless_infra()
    credentials = adapter.provisioning_credentials(infra)
    with adapter.terraform_session(infra, credentials) as env:
        assert "ARM_OIDC_TOKEN" not in env, "azurerm prefers a static token; the run must use the endpoint"
        assert env["ARM_USE_OIDC"] == "true" and env["ARM_CLIENT_ID"] == CUSTOMER_APP
        url = env["ARM_OIDC_REQUEST_URL"]
        assert url.startswith("http://127.0.0.1:") and "?" in url
        first = _fetch(f"{url}&audience=api://somewhere-else", env["ARM_OIDC_REQUEST_TOKEN"])
        second = _fetch(f"{url}&audience={AUDIENCE}", env["ARM_OIDC_REQUEST_TOKEN"])
        for body in (first, second):
            claims = _claims(body["value"])
            assert claims["sub"] == f"infra:{infra.id}", "the caller cannot pick the subject or audience"
        assert first["value"] != second["value"], "every request mints a fresh token"
        for bearer in ("wrong", None):
            with pytest.raises(urllib.error.HTTPError) as refused:
                _fetch(url, bearer)
            assert refused.value.code == 401
    with pytest.raises(urllib.error.URLError):
        _fetch(url, env["ARM_OIDC_REQUEST_TOKEN"])


def test_the_run_bearer_and_tokens_are_redacted_from_terraform_logs():
    from api.services.layout_provisioner import LayoutProvisioner

    adapter = ADAPTERS["azure"]
    infra = _keyless_infra()
    seen = {}

    def run_in_session(self, infra, config, credentials, commands):
        seen.update(credentials)
        secrets = [v for k, v in credentials.items() if v and k not in adapter.non_secret_env]
        return self._result(False, [f"leaked {credentials['ARM_OIDC_REQUEST_TOKEN']}"], secrets, error="x")

    with patch.object(LayoutProvisioner, "_run_in_session", run_in_session):
        result = LayoutProvisioner(adapter)._run(infra, "", adapter.provisioning_credentials(infra), [])
    assert seen["ARM_OIDC_REQUEST_TOKEN"] not in result["logs"]


def test_refresh_moves_a_secret_infrastructure_to_keyless_and_drops_the_secret(settings):
    from api.cloud_providers.azure import state_backend

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra(onboarded=True)
    with patch.object(state_backend, "verify_resource_group_access") as probe:
        response = _refresh(infra, trust_mode="web_identity", tenant_id=TENANT, client_id=LEGACY_APP)
    assert response.status_code == 201, response.data
    assert probe.called, "Launchpad proves the federated credential before it forgets the secret"
    infra = _fresh(infra)
    assert infra.provider_credential is None
    assert infra.provider_identity["trust_mode"] == "web_identity"
    assert infra.provider_identity["client_id"] == LEGACY_APP


def test_refresh_migration_keeps_the_secret_when_federation_does_not_work_yet(settings):
    from api.cloud_providers.azure import state_backend

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra(onboarded=True)
    with patch.object(state_backend, "verify_resource_group_access",
                      side_effect=state_backend.StateBackendError("sign-in failed (HTTP 400)")):
        response = _refresh(infra, trust_mode="web_identity", tenant_id=TENANT, client_id=LEGACY_APP)
    assert response.status_code == 409 and response.data["code"] == "federation_pending"
    assert _fresh(infra).provider_credential is not None


def test_refresh_migration_refuses_another_tenant(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    infra = _infra(onboarded=True)
    response = _refresh(infra, trust_mode="web_identity", tenant_id="99999999-2222-4333-8444-555555555555",
                        client_id=LEGACY_APP)
    assert response.status_code == 403
    assert _fresh(infra).provider_identity.get("trust_mode") is None


def test_a_secret_refresh_on_a_keyless_infrastructure_is_refused():
    infra = _keyless_infra()
    response = _refresh(infra, trust_mode="client_secret", tenant_id=TENANT)
    assert response.status_code == 409 and response.data["code"] == "trust_mode_mismatch"
    assert _fresh(infra).provider_identity["trust_mode"] == "web_identity"


def test_another_infrastructures_token_names_another_subject():
    first, second = _keyless_infra(), _keyless_infra()
    adapter = ADAPTERS["azure"]
    subjects = {_claims(adapter.provisioning_credentials(i)["ARM_OIDC_TOKEN"])["sub"] for i in (first, second)}
    assert subjects == {f"infra:{first.id}", f"infra:{second.id}"}
