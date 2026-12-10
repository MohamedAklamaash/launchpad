"""F10: one onboarding callback URL for gcp and azure. Same token burn, throttle and uniform
account-mismatch answer as AWS; the provider identity is the ExternalId-equivalent binding
(identity's project/subscription must equal Infrastructure.code); an Azure client secret is
sealed with its own AAD and never echoed or logged."""
import base64
import logging
import os
import sys
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db

PROJECT = "acme-prod-123"
SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SECRET = "azure-client-secret-never-logged-~42"


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    settings.DEMO_MODE = True
    yield fake.InfraQueue
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


@pytest.fixture
def producer(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", fake)
    return fake


def _infra(provider, code, *, compute="cloud_run", is_mock=False):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=compute,
        max_cpu=4, max_memory=8, code=code, region="us-central1", organization_id=uuid.uuid4(),
    )
    if is_mock:
        Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
        infra.refresh_from_db()
    return infra, infra.issue_onboarding_token()


def _post(infra, token, **body):
    from api.views.infrastructure import infrastructure_onboarding_callback

    payload = {"infra_id": str(infra.id), "onboarding_token": token, "account_id": infra.code, **body}
    request = APIRequestFactory().post("/api/v1/infrastructures/onboarding/callback/", payload, format="json")
    return infrastructure_onboarding_callback(request)


def _gcp_body(**identity):
    return {"provider": "gcp", "identity": {
        "project_id": PROJECT, "project_number": "123456789012",
        "service_account_email": f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com", **identity}}


def _azure_body(secret=SECRET, **identity):
    body = {"provider": "azure", "identity": {
        "tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT,
        "resource_group": "launchpad-rg", **identity}}
    if secret is not None:
        body["credentials"] = {"client_secret": secret}
    return body


def _fresh(infra):
    infra.refresh_from_db()
    return infra


def test_gcp_onboarding_burns_the_token_and_stores_only_public_identity(_env, producer):
    infra, token = _infra("gcp", PROJECT)
    response = _post(infra, token, **_gcp_body(), policy_version=1)

    assert response.status_code == 202, response.data
    infra = _fresh(infra)
    assert infra.onboarding_token_used_at is not None
    assert infra.is_cloud_authenticated is True
    assert infra.provider_identity == {
        "project_id": PROJECT, "project_number": "123456789012",
        "service_account_email": f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"}
    assert infra.provider_credential is None
    _env.enqueue_provision.assert_called_once_with(str(infra.id))
    assert producer.publish_infra_created.call_args.kwargs["cloud_provider"] == "gcp"


def test_replaying_a_successful_gcp_callback_is_refused(_env, producer):
    infra, token = _infra("gcp", PROJECT)
    assert _post(infra, token, **_gcp_body()).status_code == 202
    replay = _post(infra, token, **_gcp_body())
    assert replay.status_code == 403
    assert replay.data["error"] == "Onboarding token already used"
    _env.enqueue_provision.assert_called_once()


def test_identity_naming_another_project_looks_exactly_like_an_unknown_infra(producer):
    infra, token = _infra("gcp", PROJECT)
    mismatch = _post(infra, token, **_gcp_body(project_id="other-project-9"))
    unknown = _post(infra, token, **_gcp_body(), account_id="someone-else-1")
    assert mismatch.status_code == unknown.status_code == 403
    assert mismatch.data == unknown.data
    assert _fresh(infra).onboarding_token_used_at is None


@pytest.mark.parametrize("identity,message", [
    ({"service_account_email": "deployer@other-project-9.iam.gserviceaccount.com"}, "service_account_email"),
    ({"service_account_email": "someone@gmail.com"}, "service_account_email"),
    ({"project_number": "12ab"}, "project_number"),
])
def test_malformed_gcp_identity_is_400_and_keeps_the_token(producer, identity, message):
    infra, token = _infra("gcp", PROJECT)
    response = _post(infra, token, **_gcp_body(**identity))
    assert response.status_code == 400
    assert message in response.data["error"]
    assert _fresh(infra).onboarding_token_used_at is None


def test_provider_must_match_the_infrastructure(producer):
    infra, token = _infra("gcp", PROJECT)
    response = _post(infra, token, **{**_gcp_body(), "provider": "azure"})
    assert response.status_code == 400
    assert _fresh(infra).onboarding_token_used_at is None


def test_azure_secret_is_sealed_with_its_own_aad_and_never_echoed_or_logged(producer, caplog):
    from api.services.provider_onboarding import open_provider_credential
    from shared.crypto.github_token import GithubTokenCryptoError, load_keys, open_token

    infra, token = _infra("azure", SUBSCRIPTION, compute="container_apps")
    with caplog.at_level(logging.DEBUG):
        response = _post(infra, token, **_azure_body())

    assert response.status_code == 202, response.data
    infra = _fresh(infra)
    assert infra.provider_identity == {"tenant_id": TENANT, "subscription_id": SUBSCRIPTION,
                                       "client_id": CLIENT, "resource_group": "launchpad-rg"}
    assert infra.provider_credential.startswith("enc:v1:") and SECRET not in infra.provider_credential
    assert open_provider_credential(infra.provider_credential) == SECRET
    keys = load_keys(os.environ["PROVIDER_CREDENTIAL_ENCRYPTION_KEYS"], is_dev=False)
    with pytest.raises(GithubTokenCryptoError):
        open_token(infra.provider_credential, keys)
    assert SECRET not in str(response.data)
    assert SECRET not in caplog.text + "".join(str(r.__dict__) for r in caplog.records)
    assert SECRET not in str(producer.mock_calls)


def test_azure_needs_a_secret_unless_the_infrastructure_is_a_demo_mock(producer, monkeypatch):
    real, token = _infra("azure", SUBSCRIPTION, compute="aks")
    assert _post(real, token, **_azure_body(secret=None)).status_code == 400
    assert _fresh(real).onboarding_token_used_at is None

    monkeypatch.setattr("api.views.aws_availability.is_dev_mode", lambda _mode: True)

    demo, demo_token = _infra("azure", SUBSCRIPTION, compute="aks", is_mock=True)
    assert _post(demo, demo_token, **_azure_body(secret=None)).status_code == 202
    assert _fresh(demo).provider_credential is None


@pytest.mark.parametrize("identity", [{"tenant_id": "nope"}, {"client_id": "x"}, {"resource_group": "a/b"}])
def test_malformed_azure_identity_is_400(producer, identity):
    infra, token = _infra("azure", SUBSCRIPTION)
    response = _post(infra, token, **_azure_body(**identity))
    assert response.status_code == 400
    assert _fresh(infra).onboarding_token_used_at is None


def test_azure_subscription_mismatch_is_the_uniform_403(producer):
    infra, token = _infra("azure", SUBSCRIPTION)
    response = _post(infra, token, **_azure_body(subscription_id=str(uuid.uuid4())))
    assert response.status_code == 403
    assert _fresh(infra).onboarding_token_used_at is None


def test_outside_demo_a_preview_provider_cannot_be_onboarded(settings, producer):
    settings.DEMO_MODE = False
    infra, token = _infra("gcp", PROJECT)
    refused = _post(infra, token, **_gcp_body())
    assert refused.status_code == 409
    assert refused.data["code"] == "provider_preview_unavailable"
    mock = _post(infra, token, **_gcp_body(), mock=True)
    assert mock.status_code == 400
    assert mock.data["code"] == "mock_script_rejected"
    assert _fresh(infra).onboarding_token_used_at is None


def test_wrong_token_is_refused_before_any_identity_handling(producer):
    infra, _ = _infra("gcp", PROJECT)
    response = _post(infra, "not-the-token", **_gcp_body())
    assert response.status_code == 403
    assert _fresh(infra).provider_identity is None


def test_an_aws_infrastructure_rejects_a_non_aws_provider_claim(producer):
    from api.models.infrastructure import Infrastructure

    infra, token = _infra("aws", "123456789012", compute="ecs_fargate")
    with patch("api.cloud_providers.aws.authenticate.authenticate_infrastructure") as auth:
        response = _post(infra, token, provider="gcp")
    assert response.status_code == 400
    auth.assert_not_called()
    assert Infrastructure.objects.get(id=infra.id).onboarding_token_used_at is None


def test_reported_policy_version_never_exceeds_the_providers_current_version(producer):
    from api.cloud_providers.registry import adapter_for

    infra, token = _infra("gcp", PROJECT)
    assert _post(infra, token, **_gcp_body(), policy_version=10_000).status_code == 202
    ceiling = adapter_for("gcp").current_policy_version()
    assert _fresh(infra).policy_version == ceiling
