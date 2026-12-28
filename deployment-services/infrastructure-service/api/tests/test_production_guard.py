import os
import subprocess
import sys
import types
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIRequestFactory, force_authenticate
from shared.mode import (
    DEMO_INFRASTRUCTURE_MESSAGE,
    PLATFORM_AWS_NOT_CONFIGURED_MESSAGE,
    ProductionGuardError,
    normalize_mode,
    placeholder_platform_vars,
    platform_aws_configured,
)

SERVICE_DIR = Path(__file__).resolve().parents[2]
REAL_PLATFORM_ENV = {
    "AWS_ACCESS_KEY_ID": "AKIAREALPLATFORMKEY1",
    "AWS_SECRET_ACCESS_KEY": "real-looking-secret-value",
    "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN": "arn:aws:iam::403260035234:user/launchpad-platform",
}
PLACEHOLDER_PLATFORM_ENV = {
    "AWS_ACCESS_KEY_ID": "test-aws-access-key-id",
    "AWS_SECRET_ACCESS_KEY": "test-aws-secret-access-key",
    "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN": "arn:aws:iam::123456789012:user/launchpad-platform",
}
PLATFORM_VARS = tuple(REAL_PLATFORM_ENV)


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("DEPLOY_ENV", "production")
    monkeypatch.delenv("ALLOW_NO_PLATFORM_AWS", raising=False)
    monkeypatch.setattr("api.common.envs.application.app_config", MagicMock(mode="prod"))
    monkeypatch.setattr("api.views.aws_availability.app_config", MagicMock(mode="prod"))


def _set_env(monkeypatch, values):
    for key, value in values.items():
        monkeypatch.setenv(key, value)


@pytest.fixture(autouse=True)
def _stub_infra_queue():
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    sys.modules["api.services.infra_queue"] = fake
    try:
        yield
    finally:
        if previous is not None:
            sys.modules["api.services.infra_queue"] = previous
        else:
            sys.modules.pop("api.services.infra_queue", None)


@pytest.fixture(autouse=True)
def _no_budget(monkeypatch):
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)


@pytest.fixture
def make_infra(db):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(*, is_mock=False, code="210987654321"):
        user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
        infra = Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
            max_cpu=1024, max_memory=512, code=code, metadata={},
        )
        if is_mock:
            Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
            infra.refresh_from_db()
        return infra
    return _make


def test_dev_mode_is_refused_when_deploy_env_is_production(monkeypatch):
    monkeypatch.setenv("DEPLOY_ENV", "production")
    with pytest.raises(ProductionGuardError, match="MODE=dev"):
        normalize_mode("dev")
    assert normalize_mode("prod") == "prod"


def test_dev_mode_still_works_outside_production(monkeypatch):
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    assert normalize_mode("dev") == "dev"
    monkeypatch.setenv("DEPLOY_ENV", "demo")
    assert normalize_mode("dev") == "dev"


@pytest.mark.parametrize("value", [
    "test-aws-access-key-id", "CHANGE_ME", "", "test",
    "arn:aws:iam::123456789012:user/launchpad-platform",
    "arn:aws:iam::000000000000:user/dev-placeholder",
])
def test_placeholder_platform_values_are_detected(monkeypatch, value):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", value)
    assert placeholder_platform_vars(["AWS_ACCESS_KEY_ID"]) == ["AWS_ACCESS_KEY_ID"]


def test_platform_aws_is_only_gated_in_production(monkeypatch):
    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    assert platform_aws_configured(PLATFORM_VARS)
    monkeypatch.setenv("DEPLOY_ENV", "production")
    assert not platform_aws_configured(PLATFORM_VARS)
    _set_env(monkeypatch, REAL_PLATFORM_ENV)
    assert platform_aws_configured(PLATFORM_VARS)


def _import_settings(extra: dict) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "DJANGO_SECRET": "x" * 60,
        "JWT_SECRET": "x" * 40,
        "INTERNAL_API_TOKEN": "x" * 40,
        "DJANGO_PORT": "8003",
        "PLATFORM_BASE_DOMAIN": "launchpad.test",
        "INFRASTRUCTURE_DB_URL": "postgres://a:b@h:5432/n",
        "DATABASE_USER_NAME": "a", "DATABASE_PASSWORD": "b", "DATABASE_HOST": "h",
        "DATABASE_PORT": "5432", "DATABASE_NAME": "n",
        **extra,
    }
    return subprocess.run(
        [sys.executable, "-c", "import core.settings"],
        cwd=SERVICE_DIR, env=env, capture_output=True, text=True, timeout=120, check=False,
    )


def test_startup_refuses_dev_mode_in_production():
    result = _import_settings({**REAL_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "dev"})
    assert result.returncode != 0
    assert "MODE=dev (mocked AWS) is forbidden" in result.stderr


def test_startup_refuses_placeholder_platform_values_in_production():
    result = _import_settings({**PLACEHOLDER_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod"})
    assert result.returncode != 0
    assert "placeholder platform AWS values in production" in result.stderr
    assert "test-aws-access-key-id" not in result.stderr


def test_startup_allows_placeholders_with_explicit_opt_out():
    result = _import_settings({
        **PLACEHOLDER_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod",
        "ALLOW_NO_PLATFORM_AWS": "1",
    })
    assert "ProductionGuardError" not in result.stderr


def test_startup_refuses_aws_emulator_endpoint_in_production():
    result = _import_settings({
        **REAL_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod",
        "AWS_ENDPOINT_URL": "http://floci:4566",
    })
    assert result.returncode != 0
    assert "AWS_ENDPOINT_URL" in result.stderr


def test_startup_refuses_cloud_api_emulator_endpoints_in_production():
    result = _import_settings({
        **REAL_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod",
        "CLOUD_API_ENDPOINT_URL_GCP": "http://127.0.0.1:8601",
    })
    assert result.returncode != 0
    assert "CLOUD_API_ENDPOINT_URL_GCP" in result.stderr


def test_dns_writer_startup_refuses_placeholder_dns_values_in_production():
    result = _import_settings({
        "LAUNCHPAD_PROCESS_ROLE": "dns_writer", "DEPLOY_ENV": "production", "MODE": "prod",
        "JWT_SECRET": "", "INTERNAL_API_TOKEN": "",
        "DNS_WRITER_DB_USER": "u", "DNS_WRITER_DB_PASSWORD": "p",
        "PLATFORM_DNS_ZONE_ID": "test-zone", "PLATFORM_DNS_ACCOUNT_ID": "test-account",
        "PLATFORM_DNS_ACCESS_KEY_ID": "test-key", "PLATFORM_DNS_SECRET_ACCESS_KEY": "test-secret",
    })
    assert result.returncode != 0
    assert "dns_writer: placeholder platform AWS values" in result.stderr


def test_dns_writer_starts_in_prod_mode_without_the_platform_principal():
    result = _import_settings({
        "LAUNCHPAD_PROCESS_ROLE": "dns_writer", "DEPLOY_ENV": "production", "MODE": "prod",
        "JWT_SECRET": "", "INTERNAL_API_TOKEN": "", "ALLOW_NO_PLATFORM_AWS": "1",
        "DNS_WRITER_DB_USER": "u", "DNS_WRITER_DB_PASSWORD": "p",
        "PLATFORM_DNS_ZONE_ID": "test-zone", "PLATFORM_DNS_ACCOUNT_ID": "test-account",
        "PLATFORM_DNS_ACCESS_KEY_ID": "test-key", "PLATFORM_DNS_SECRET_ACCESS_KEY": "test-secret",
    })
    assert result.returncode == 0, result.stderr


def test_startup_without_deploy_env_keeps_dev_mode_working():
    result = _import_settings({**PLACEHOLDER_PLATFORM_ENV, "MODE": "dev"})
    assert "ProductionGuardError" not in result.stderr


def _onboarding_callback(infra, token, **extra):
    from api.views.infrastructure import infrastructure_onboarding_callback

    request = APIRequestFactory().post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": str(infra.id), "account_id": infra.code, "onboarding_token": token, **extra},
        format="json",
    )
    return infrastructure_onboarding_callback(request)


def _claimed(infra) -> bool:
    infra.refresh_from_db()
    return infra.onboarding_token_used_at is not None


def test_onboarding_callback_refuses_demo_infra_in_production(production, monkeypatch, make_infra):
    _set_env(monkeypatch, REAL_PLATFORM_ENV)
    infra = make_infra(is_mock=True)
    token = infra.issue_onboarding_token()
    with patch("api.services.infrastructure.InfrastructureService.claim_and_authenticate") as claim:
        response = _onboarding_callback(infra, token)
    assert response.status_code == 409
    assert response.data == {"error": DEMO_INFRASTRUCTURE_MESSAGE, "code": "demo_infrastructure"}
    claim.assert_not_called()
    assert not _claimed(infra)


def test_onboarding_callback_refuses_mock_script_runs_outside_dev(production, monkeypatch, make_infra):
    _set_env(monkeypatch, REAL_PLATFORM_ENV)
    infra = make_infra()
    token = infra.issue_onboarding_token()
    response = _onboarding_callback(infra, token, mock=True)
    assert response.status_code == 400
    assert response.data["code"] == "mock_script_rejected"
    assert not _claimed(infra)


def test_onboarding_callback_explains_missing_platform_aws(production, monkeypatch, make_infra):
    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    infra = make_infra()
    token = infra.issue_onboarding_token()
    with patch("api.cloud_providers.aws.trust.boto3") as boto3_mock:
        response = _onboarding_callback(infra, token)
    assert response.status_code == 503
    assert response.data == {
        "error": PLATFORM_AWS_NOT_CONFIGURED_MESSAGE, "code": "platform_aws_not_configured",
    }
    boto3_mock.client.assert_not_called()
    assert not _claimed(infra)


def test_assume_role_refuses_before_any_sts_call_without_platform_aws(production, monkeypatch, make_infra):
    from api.cloud_providers.aws import authenticate as auth_mod
    from shared.mode import PlatformAwsNotConfigured

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    monkeypatch.setattr(auth_mod, "is_dev_mode", lambda _mode: False)
    infra = make_infra()
    with patch("api.cloud_providers.aws.trust.boto3") as boto3_mock, pytest.raises(PlatformAwsNotConfigured):
        auth_mod.authenticate_infrastructure(infra)
    boto3_mock.client.assert_not_called()


def _policy_refresh(make_infra, monkeypatch, **payload):
    from api.models.script_api_key import ScriptApiKey
    from api.views.script_api_key import infrastructure_policy_refresh_callback

    monkeypatch.setattr("django.conf.settings.ORGS_ENABLED", False, raising=False)
    infra = make_infra()
    plaintext = ScriptApiKey.issue(infra.user)
    payload.setdefault("account_id", infra.code)
    request = APIRequestFactory().post(
        "/api/v1/infrastructures/policy-refresh/callback/",
        {"infra_id": str(infra.id), "policy_version": 99, **payload},
        format="json", HTTP_X_API_KEY=plaintext,
    )
    response = infrastructure_policy_refresh_callback(request)
    infra.refresh_from_db()
    return response, infra


@pytest.mark.parametrize("payload", [
    {"mock": True},
    {"caller_arn": "arn:aws:iam::210987654321:user/mock"},
])
def test_policy_refresh_refuses_mock_script_runs_outside_dev(production, monkeypatch, make_infra, payload):
    response, infra = _policy_refresh(make_infra, monkeypatch, **payload)
    assert response.status_code == 400
    assert response.data["code"] == "mock_script_rejected"
    assert infra.policy_version != 99


def test_policy_refresh_refuses_a_different_account(monkeypatch, make_infra):
    response, infra = _policy_refresh(make_infra, monkeypatch, account_id="999999999999")
    assert response.status_code == 400
    assert "does not match" in response.data["error"]
    assert infra.policy_version != 99


def test_create_infrastructure_refuses_without_platform_aws(production, monkeypatch, db):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.views.infrastructure import infrastructure_list_create

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    monkeypatch.setattr("api.services.infrastructure.orgs_enabled", lambda: False, raising=False)
    user = User.objects.create(id=uuid.uuid4(), email="c@example.com", user_name="c", role="super_admin")
    request = APIRequestFactory().post(
        "/api/v1/infrastructures/",
        {"name": "real-one", "cloud_provider": "aws", "code": "210987654321",
         "max_cpu": 2, "max_memory": 4},
        format="json",
    )
    force_authenticate(request, user=user)
    response = infrastructure_list_create(request)
    assert response.status_code == 503, response.data
    assert response.data == {"error": PLATFORM_AWS_NOT_CONFIGURED_MESSAGE}
    assert not Infrastructure.objects.filter(name="real-one").exists()


def test_costs_are_never_synthesized_for_a_demo_infra_in_production(production, make_infra):
    from datetime import date

    from api.services.cost_service import (
        InfrastructureNotConnectedError,
        get_infrastructure_costs,
    )

    infra = make_infra(is_mock=True)
    with pytest.raises(InfrastructureNotConnectedError, match="demo mode"):
        get_infrastructure_costs(infra, date(2026, 11, 1), date(2026, 12, 1))


@pytest.mark.parametrize("message", [DEMO_INFRASTRUCTURE_MESSAGE, PLATFORM_AWS_NOT_CONFIGURED_MESSAGE])
def test_guard_messages_reach_the_dashboard_unredacted(message):
    from api.services.log_redaction import redact_provisioning_text

    assert redact_provisioning_text(message).text == message


def test_startup_needs_no_platform_base_domain_without_the_legacy_zone():
    result = _import_settings({
        **REAL_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod", "PLATFORM_BASE_DOMAIN": "",
    })
    assert result.returncode == 0, result.stderr[-2000:]


def test_startup_needs_platform_base_domain_with_the_legacy_zone():
    result = _import_settings({
        **REAL_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod", "PLATFORM_BASE_DOMAIN": "",
        "LEGACY_PLATFORM_DNS_ENABLED": "true",
    })
    assert result.returncode != 0
    assert "PLATFORM_BASE_DOMAIN must be set when LEGACY_PLATFORM_DNS_ENABLED=true" in result.stderr


def test_startup_on_a_keyless_host_with_no_platform_aws_values_at_all(tmp_path):
    """The default production env: keyless trust and no AWS_* / principal in the environment at all
    (the templates leave them commented out)."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = tmp_path / "oidc.pem"
    pem.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=3072).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    pem.chmod(0o600)
    result = _import_settings({
        "DEPLOY_ENV": "production", "MODE": "prod", "PLATFORM_BASE_DOMAIN": "",
        "SESSION_BROKER_TOKEN": "s" * 40,
        "LAUNCHPAD_OIDC_ISSUER": "https://launchpad.example",
        "LAUNCHPAD_OIDC_SIGNING_KEYS": f"file:{pem}",
        "PROVIDER_CREDENTIAL_ENCRYPTION_KEYS": base64.b64encode(b"k" * 32).decode(),
    })
    assert result.returncode == 0, result.stderr[-2000:]
