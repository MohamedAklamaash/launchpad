"""Security regressions for the multi-cloud surface (lp-mc-sec review).

- A demo (is_mock) row of any provider is refused outside dev mode by the generic adapter guard,
  not only because the provider happens to be Preview today.
- The provisioning worker never runs the real (AWS terraform) path for a provider with no real
  provisioner.
- A replayed callback cannot rebind a connected infrastructure's identity or credential.
- Rejected callbacks never burn the token; responses never carry the sealed credential.
- Pre-onboarding `code` edits use the infrastructure's own provider rules.
"""
import base64
import os
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.tests.test_multicloud_onboarding_callback import (
    PROJECT,
    SUBSCRIPTION,
    _azure_body,
    _env,  # noqa: F401  (autouse fixture)
    _fresh,
    _gcp_body,
    _infra,
    _post,
    producer,  # noqa: F401  (fixture)
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("producer")]


@pytest.fixture
def production(monkeypatch):
    prod = MagicMock(mode="prod")
    monkeypatch.setattr("api.common.envs.application.app_config", prod)
    monkeypatch.setattr("api.views.aws_availability.app_config", prod)
    return prod


@pytest.mark.parametrize("provider,code,compute,body", [
    ("gcp", PROJECT, "cloud_run", _gcp_body),
    ("azure", SUBSCRIPTION, "aks", _azure_body),
])
def test_demo_row_is_refused_outside_dev_even_if_the_provider_is_available(
    production, provider, code, compute, body,
):
    infra, token = _infra(provider, code, compute=compute, is_mock=True)
    refused = _post(infra, token, **body())
    assert refused.status_code == 409
    assert refused.data["code"] == "demo_infrastructure"
    assert _fresh(infra).onboarding_token_used_at is None


def test_replay_with_a_different_identity_cannot_rebind_a_connected_azure_infra():
    infra, token = _infra("azure", SUBSCRIPTION, compute="aks")
    assert _post(infra, token, **_azure_body()).status_code == 202
    before = _fresh(infra)
    identity, credential = dict(before.provider_identity), before.provider_credential

    other_client = str(uuid.uuid4())
    replay = _post(infra, token, **_azure_body(secret="attacker-secret", client_id=other_client))
    assert replay.status_code == 403
    after = _fresh(infra)
    assert after.provider_identity == identity
    assert after.provider_credential == credential


@pytest.mark.parametrize("body,status", [
    (_gcp_body(service_account_email="x@evil.iam.gserviceaccount.com"), 400),
    (_gcp_body(project_id="another-project-1"), 403),
    ({"provider": "azure", "identity": {}}, 400),
    ({"identity": {}}, 400),
    ({**_gcp_body(), "identity": "not-a-dict"}, 400),
])
def test_every_rejection_keeps_the_token_unburned(body, status):
    infra, token = _infra("gcp", PROJECT)
    response = _post(infra, token, **body)
    assert response.status_code == status, response.data
    infra = _fresh(infra)
    assert infra.onboarding_token_used_at is None
    assert infra.provider_identity is None
    assert infra.is_cloud_authenticated is False


def test_sealed_credential_never_appears_in_the_api_response():
    from api.serializers.infrastructure import InfrastructureSerializer

    infra, token = _infra("azure", SUBSCRIPTION, compute="aks")
    response = _post(infra, token, **_azure_body())
    assert response.status_code == 202
    infra = _fresh(infra)
    assert infra.provider_credential
    data = InfrastructureSerializer.serialize_instance(infra)
    assert "provider_credential" not in data
    assert infra.provider_credential not in repr(data)
    assert infra.provider_credential not in repr(response.data)


def test_worker_never_runs_the_real_path_for_a_provider_without_a_real_provisioner(production):
    from api.models.environment import Environment
    from api.services import terraform_worker

    infra, _ = _infra("gcp", PROJECT)
    Environment.objects.create(infrastructure=infra, status="PENDING")
    with patch.object(terraform_worker, "authenticate_infrastructure") as assume, \
            patch.object(terraform_worker, "is_dev_mode", lambda _mode: False):
        try:
            terraform_worker.TerraformWorker.provision(str(infra.id))
        except ValueError as e:
            assert "no real provisioner" in str(e)
        assume.assert_not_called()
    assert Environment.objects.get(infrastructure=infra).status not in ("PROVISIONING", "UPDATING")


@pytest.mark.parametrize("provider,code,new_code,expected", [
    ("gcp", PROJECT, "  Acme-Staging-42 ", "acme-staging-42"),
    ("azure", SUBSCRIPTION, "9E8F0A1B-2C3D-4E5F-8A6B-7C8D9E0F1A2B", "9e8f0a1b-2c3d-4e5f-8a6b-7c8d9e0f1a2b"),
])
def test_code_edit_before_onboarding_uses_the_providers_rules(settings, provider, code, new_code, expected):
    from api.services.infrastructure import InfrastructureService

    settings.ORGS_ENABLED = False
    infra, _ = _infra(provider, code, compute="aks" if provider == "azure" else "cloud_run")
    updated = InfrastructureService().update_infrastructure_config(
        user_id=infra.user_id, infra_id=infra.id, update_data={"code": new_code},
    )
    assert updated["code"] == expected


@pytest.mark.parametrize("provider,code,bad", [
    ("gcp", PROJECT, "123456789012"),
    ("azure", SUBSCRIPTION, "123456789012"),
])
def test_code_edit_rejects_another_providers_id_shape(settings, provider, code, bad):
    from api.services.infrastructure import InfrastructureService

    settings.ORGS_ENABLED = False
    infra, _ = _infra(provider, code, compute="aks" if provider == "azure" else "cloud_run")
    with pytest.raises(ValueError):
        InfrastructureService().update_infrastructure_config(
            user_id=infra.user_id, infra_id=infra.id, update_data={"code": bad},
        )
    assert _fresh(infra).code == code


def test_sealing_key_is_independent_of_the_github_token_key(monkeypatch):
    from api.services.provider_onboarding import (
        open_provider_credential,
        seal_provider_credential,
    )
    from shared.crypto.github_token import GithubTokenCryptoError, load_keys, open_token

    sealed = seal_provider_credential("s3cret")
    assert open_provider_credential(sealed) == "s3cret"
    keys = load_keys(os.environ["PROVIDER_CREDENTIAL_ENCRYPTION_KEYS"], is_dev=False)
    with pytest.raises(GithubTokenCryptoError):
        open_token(sealed, keys)
    other = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", other)
    with pytest.raises(GithubTokenCryptoError):
        open_provider_credential(sealed)
