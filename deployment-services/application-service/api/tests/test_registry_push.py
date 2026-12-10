"""Platform builder push credential per provider: AWS keeps its STS-scoped ECR credential
(unchanged); other providers get a registry-scoped credential from infrastructure-service's
broker, checked against the infrastructure's own registry."""
from types import SimpleNamespace

import pytest
from aws.registry_push import PushCredentialUnavailable, push_credential_for

from api.common.naming import image_ref
from api.runtimes import broker

ACR = "lpb02f4af344f8.azurecr.io"


def _infra(provider):
    return SimpleNamespace(id="i-1", cloud_provider=provider)


def _env(registry):
    return SimpleNamespace(ecr_repository_url=registry)


def test_aws_uses_its_native_ecr_credential_and_never_the_broker(monkeypatch):
    monkeypatch.setattr(broker, "run_operation", lambda *_a: pytest.fail("AWS must not use the broker"))
    seen = []
    native = lambda infra, repo: seen.append(repo) or "ecr-credential"
    assert push_credential_for(_infra("aws"), _env("1.dkr.ecr.us-east-1.amazonaws.com/repo"), "repo",
                               native=native) == "ecr-credential"
    assert seen == ["repo"]


def test_azure_gets_a_registry_scoped_credential_from_the_broker(monkeypatch):
    calls = []

    def fake(infra_id, op, params):
        calls.append((infra_id, op, params))
        return {"registry": ACR, "username": "00000000-0000-0000-0000-000000000000",
                "password": "fake", "expires_in": 10800}

    monkeypatch.setattr(broker, "run_operation", fake)
    credential = push_credential_for(_infra("azure"), _env(ACR), ACR, native=lambda *_a: pytest.fail("not native"))
    assert calls == [("i-1", "registry_login", {})]
    assert credential.registry == ACR and credential.password == "fake"
    assert "fake" not in repr(credential)
    assert list(credential.docker_config_json()["auths"]) == [ACR]


def test_a_credential_for_another_registry_is_refused(monkeypatch):
    monkeypatch.setattr(broker, "run_operation", lambda *_a: {
        "registry": "attacker.azurecr.io", "username": "u", "password": "p", "expires_in": 60})
    with pytest.raises(PushCredentialUnavailable, match="different registry"):
        push_credential_for(_infra("azure"), _env(ACR), ACR, native=None)


def test_broker_refusals_surface_readably(monkeypatch):
    def refuse(*_a):
        raise broker.RuntimeBrokerError("Google Cloud has no runtime operation 'registry_login'")

    monkeypatch.setattr(broker, "run_operation", refuse)
    with pytest.raises(PushCredentialUnavailable, match="no runtime operation 'registry_login'"):
        push_credential_for(_infra("gcp"), _env("us-central1-docker.pkg.dev/p/r"), "r", native=None)


@pytest.mark.parametrize("registry,expected", [
    ("210987654321.dkr.ecr.us-west-2.amazonaws.com/lp-repo", "210987654321.dkr.ecr.us-west-2.amazonaws.com/lp-repo:t"),
    ("us-central1-docker.pkg.dev/acme/lp-repo", "us-central1-docker.pkg.dev/acme/lp-repo:t"),
    (ACR, f"{ACR}/shop-api:t"),
])
def test_image_ref_keeps_ecr_destinations_byte_identical(registry, expected):
    assert image_ref(registry, "Shop API", "t") == expected
