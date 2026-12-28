import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from shared.mode import (
    DEMO_INFRASTRUCTURE_MESSAGE,
    PLATFORM_AWS_NOT_CONFIGURED_MESSAGE,
    PlatformAwsNotConfigured,
)

SERVICE_DIR = Path(__file__).resolve().parents[2]
REAL_PLATFORM_ENV = {
    "AWS_ACCESS_KEY_ID": "AKIAREALPLATFORMKEY1",
    "AWS_SECRET_ACCESS_KEY": "real-looking-secret-value",
    "PLATFORM_BUILDER_SOURCE_BUCKET": "launchpad-platform-builder-sources-403260035234",
    "PLATFORM_BUILDER_LAUNCHER_ROLE_ARN": "arn:aws:iam::403260035234:role/launchpad-platform-builder-launcher",
    "PLATFORM_BUILDER_CLUSTER": "launchpad-platform-builder",
    "PLATFORM_BUILDER_TASK_DEFINITION": "launchpad-platform-builder-kaniko",
    "PLATFORM_BUILDER_SUBNET_IDS": "subnet-0a1b2c3d,subnet-4e5f6a7b",
    "PLATFORM_BUILDER_SECURITY_GROUP_ID": "sg-0a1b2c3d4e5f",
    "PLATFORM_BUILDER_LOG_GROUP": "/launchpad/platform-builder",
}
PLACEHOLDER_PLATFORM_ENV = {key: f"test-{key.lower()}" for key in REAL_PLATFORM_ENV}


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("DEPLOY_ENV", "production")
    monkeypatch.delenv("ALLOW_NO_PLATFORM_AWS", raising=False)


def _set_env(monkeypatch, values):
    for key, value in values.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def make_app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(*, is_mock):
        user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
        infra = Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
            max_cpu=1024, max_memory=2048, is_mock=is_mock, code="210987654321",
            is_cloud_authenticated=True,
        )
        app = Application.objects.create(
            user=user, infrastructure=infra, name=f"app-{uuid.uuid4().hex[:8]}",
            project_remote_url="https://github.com/o/r", project_branch="main",
            project_commit_hash="a" * 40, port=8080, alloted_cpu=256, alloted_memory=512,
            status="ACTIVE",
        )
        return app, infra
    return _make


def _deploy(monkeypatch, app, infra):
    from api.views.application import ApplicationDeployView

    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_update_application",
        staticmethod(lambda *_a: True),
    )
    enqueue = MagicMock()
    monkeypatch.setattr("api.views.application.DeploymentQueue.enqueue_deployment", enqueue)
    response = ApplicationDeployView().post(
        SimpleNamespace(user=SimpleNamespace(id=infra.user_id)), pk=str(app.id),
    )
    return response, enqueue


def test_deploy_to_a_demo_infra_is_refused_in_production(production, monkeypatch, make_app):
    _set_env(monkeypatch, REAL_PLATFORM_ENV)
    app, infra = make_app(is_mock=True)
    response, enqueue = _deploy(monkeypatch, app, infra)
    assert response.status_code == 409
    assert response.data == {"error": DEMO_INFRASTRUCTURE_MESSAGE, "code": "demo_infrastructure"}
    enqueue.assert_not_called()


def test_deploy_is_refused_readably_without_platform_aws(production, monkeypatch, make_app):
    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    app, infra = make_app(is_mock=False)
    response, enqueue = _deploy(monkeypatch, app, infra)
    assert response.status_code == 409
    assert response.data == {
        "error": PLATFORM_AWS_NOT_CONFIGURED_MESSAGE, "code": "platform_aws_not_configured",
    }
    enqueue.assert_not_called()


def test_deploy_is_queued_when_platform_aws_is_real(production, monkeypatch, make_app):
    _set_env(monkeypatch, REAL_PLATFORM_ENV)
    app, infra = make_app(is_mock=False)
    response, enqueue = _deploy(monkeypatch, app, infra)
    assert response.status_code == 202
    enqueue.assert_called_once()


def test_demo_infra_is_not_blocked_outside_production(monkeypatch, make_app):
    from api.services.exit_enforcement import require_accepts_changes

    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    _app, infra = make_app(is_mock=True)
    require_accepts_changes(infra)


def test_customer_assume_role_refuses_before_any_sts_call(production, monkeypatch):
    from aws import session as session_mod

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    infra = SimpleNamespace(id=uuid.uuid4(), code="210987654321", is_mock=False, metadata={})
    with patch.object(session_mod, "boto3") as boto3_mock, pytest.raises(PlatformAwsNotConfigured):
        session_mod._assume_role_raw(infra)
    boto3_mock.client.assert_not_called()


def test_builder_launcher_refuses_before_any_sts_call(production, monkeypatch):
    from aws import platform_builder

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    with patch.object(platform_builder, "boto3") as boto3_mock, pytest.raises(PlatformAwsNotConfigured):
        platform_builder._launcher_session()
    boto3_mock.client.assert_not_called()


def test_a_mock_infra_never_gets_a_mock_build_outside_dev(monkeypatch):
    from api.builds import registry

    environment = SimpleNamespace(
        build_project="infra-x-build", build_source_bucket="b", ecr_repository_url="1.dkr.ecr.x/repo",
    )
    infra = SimpleNamespace(id=uuid.uuid4(), is_mock=True, cloud_provider="aws")
    assert registry.select_backend(infra, environment).id == "codebuild"

    monkeypatch.setattr(registry, "_environment_for", lambda _infra: environment)
    application = SimpleNamespace(name="app", build_context="", dockerfile_path="Dockerfile")
    with pytest.raises(ValueError, match="misconfigured"):
        registry.start_build(application, infra, "a" * 40)


def _import_settings(extra: dict) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "DJANGO_SECRET": "x" * 60, "JWT_SECRET": "x" * 40, "INTERNAL_API_TOKEN": "x" * 40,
        "DJANGO_PORT": "8002", "RABBITMQ_URL": "amqp://guest:guest@127.0.0.1:1/",
        "REDIS_HOST": "r", "REDIS_PORT": "1", "REDIS_PASSWORD": "p", "REDIS_DB": "1",
        "DATABASE_USER_NAME": "a", "DATABASE_PASSWORD": "b", "DATABASE_HOST": "h",
        "DATABASE_PORT": "5432", "DATABASE_NAME": "n",
        "APPLICATION_DB_URL": "postgres://a:b@h:5432/n", "RUNTIME_LOGS_CURSOR_SECRET": "c" * 40,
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
    assert "application-service: placeholder platform AWS values in production" in result.stderr
    assert "AWS_ACCESS_KEY_ID" in result.stderr
    assert "PLATFORM_BUILDER_CLUSTER" not in result.stderr


def test_builder_values_are_not_required_while_builds_run_in_the_customer_account():
    keys_only = {k: v for k, v in REAL_PLATFORM_ENV.items() if not k.startswith("PLATFORM_BUILDER_")}
    result = _import_settings({**keys_only, "DEPLOY_ENV": "production", "MODE": "prod"})
    assert "ProductionGuardError" not in result.stderr, result.stderr


def test_the_legacy_platform_builder_requires_its_values_in_production():
    result = _import_settings({
        **PLACEHOLDER_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod",
        "LEGACY_PLATFORM_BUILDER_ENABLED": "true",
    })
    assert result.returncode != 0
    assert "PLATFORM_BUILDER_CLUSTER" in result.stderr


def test_startup_allows_placeholders_with_explicit_opt_out():
    result = _import_settings({
        **PLACEHOLDER_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod",
        "ALLOW_NO_PLATFORM_AWS": "1",
    })
    assert "ProductionGuardError" not in result.stderr


def test_keyless_host_needs_no_platform_keys_at_startup():
    result = _import_settings({
        **PLACEHOLDER_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod",
        "SESSION_BROKER_TOKEN": "b" * 32,
    })
    assert "ProductionGuardError" not in result.stderr, result.stderr


def test_without_the_broker_the_platform_keys_are_still_required():
    result = _import_settings({**PLACEHOLDER_PLATFORM_ENV, "DEPLOY_ENV": "production", "MODE": "prod"})
    assert result.returncode != 0
    assert "AWS_ACCESS_KEY_ID" in result.stderr


def test_external_id_assume_role_still_requires_the_keys(production, monkeypatch):
    from aws import session as session_mod

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    monkeypatch.setenv("SESSION_BROKER_TOKEN", "b" * 32)
    infra = SimpleNamespace(id=uuid.uuid4(), code="210987654321", is_mock=False, metadata={})
    with patch.object(session_mod, "boto3") as boto3_mock, pytest.raises(PlatformAwsNotConfigured):
        session_mod._assume_role_with_external_id(infra)
    boto3_mock.client.assert_not_called()


def test_changes_to_a_keyless_infra_need_no_platform_keys(production, monkeypatch):
    from api.common.envs import application as envs_mod
    from api.services.exit_enforcement import (
        PlatformAwsNotConfiguredError,
        require_accepts_changes,
    )

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    monkeypatch.setattr(envs_mod, "PLATFORM_AWS_ENV_VARS", ())
    keyless = SimpleNamespace(exited_at=None, is_mock=False, provider_identity={"trust_mode": "web_identity"})
    require_accepts_changes(keyless)

    external_id = SimpleNamespace(exited_at=None, is_mock=False, cloud_provider="aws", provider_identity={})
    with pytest.raises(PlatformAwsNotConfiguredError):
        require_accepts_changes(external_id)


@pytest.mark.parametrize("provider,identity", [
    ("byo", {"connect_mode": "agent", "namespace": "launchpad"}),
    ("gcp", {"provider": "projects/1/locations/global/workloadIdentityPools/launchpad/providers/lp"}),
    ("azure", {"trust_mode": "web_identity"}),
])
def test_changes_to_a_non_aws_infra_never_need_platform_aws_keys(production, monkeypatch, provider, identity):
    """Real run (lp-real-e2e): on a keyless production host (no platform AWS keys, by design) creating an
    app on a bring-your-own Kubernetes infrastructure answered 409 platform_aws_not_configured, because
    the guard asked every non-keyless infrastructure for the AWS keys. Only AWS on external_id needs them."""
    from api.common.envs import application as envs_mod
    from api.services.exit_enforcement import require_accepts_changes

    _set_env(monkeypatch, PLACEHOLDER_PLATFORM_ENV)
    monkeypatch.setattr(envs_mod, "PLATFORM_AWS_ENV_VARS", ())
    infra = SimpleNamespace(exited_at=None, is_mock=False, cloud_provider=provider, provider_identity=identity)
    require_accepts_changes(infra)


def test_startup_on_a_keyless_host_with_no_platform_aws_values_at_all():
    """The default production env (keyless trust, in-account builds): the templates leave every
    platform AWS key commented out, so none is in the environment."""
    import base64

    from cryptography.fernet import Fernet

    result = _import_settings({
        "DEPLOY_ENV": "production", "MODE": "prod", "SESSION_BROKER_TOKEN": "s" * 40,
        "LEGACY_PLATFORM_BUILDER_ENABLED": "false",
        "APP_ENVS_ENCRYPTION_KEYS": Fernet.generate_key().decode(),
        "GITHUB_TOKEN_ENCRYPTION_KEYS": base64.b64encode(b"g" * 32).decode(),
    })
    assert result.returncode == 0, result.stderr[-2000:]
