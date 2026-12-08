"""Go-live fixes: a deploy must not write back stale fields, deterministic build
failures are not retried, build-service config names stay internal, and the app detail
response carries webhook status."""
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from aws import platform_builder
from aws.github_source import SourceFetchError
from aws.platform_builder import BuildError, BuildHandle, BuildResult

from api.mock.mock_session import MockSession
from api.services.application_deployment_service import ApplicationDeploymentService

ACCOUNT_ID = "123456789012"
OLD_SHA = "a" * 40
NEW_SHA = "b" * 40
DIGEST = "sha256:" + "d" * 64


@pytest.fixture
def new_app(schema_db):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
        max_cpu=1024, max_memory=2048, is_mock=True, code=ACCOUNT_ID,
        is_cloud_authenticated=True,
    )
    Environment.objects.create(
        infrastructure=infra, status="ACTIVE", vpc_id="vpc-1",
        cluster_arn=f"arn:aws:ecs:us-east-1:{ACCOUNT_ID}:cluster/c",
        alb_arn=f"arn:aws:elasticloadbalancing:us-east-1:{ACCOUNT_ID}:loadbalancer/app/a/1",
        alb_dns="alb.example.com", alb_security_group_id="sg-alb",
        ecr_repository_url=f"{ACCOUNT_ID}.dkr.ecr.us-east-1.amazonaws.com/launchpad-abc",
        ecs_task_execution_role_arn=f"arn:aws:iam::{ACCOUNT_ID}:role/exec",
    )
    return Application.objects.create(
        user=user, infrastructure=infra, name="my-app",
        project_remote_url="https://github.com/o/r", project_branch="main",
        project_commit_hash=OLD_SHA, envs={"MODE": "old"}, port=8080,
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )


@pytest.fixture
def service(monkeypatch):
    svc = ApplicationDeploymentService()
    session = MockSession(region="us-east-1", account_id=ACCOUNT_ID)
    monkeypatch.setattr(svc, "_create_aws_session", lambda _infra: session)
    return svc


def _handle(application, infrastructure, sha):
    return BuildHandle(
        build_id=f"platform-{uuid.uuid4().hex}", infrastructure=infrastructure,
        application_id=str(application.id), repository_name="launchpad-abc",
        image_tag=f"my-app-{sha}", sha=sha, destination=f"...:my-app-{sha}",
        is_mock=False, task_arn="task-arn-1",
    )


def _concurrent_edit(app_id):
    from api.models.application import Application

    Application.objects.filter(id=app_id).update(
        project_commit_hash=NEW_SHA, envs={"MODE": "edited"}, name="renamed", port=9090,
    )


def _patch_build(monkeypatch, on_wait):
    prefix = "api.services.application_deployment_service"
    monkeypatch.setattr(f"{prefix}.resolve_commit_sha", lambda application, ref=None: OLD_SHA)
    monkeypatch.setattr(f"{prefix}.platform_builder.start_build", _handle)

    def _wait(handle):
        on_wait()
        return BuildResult(image_tag=handle.image_tag, resolved_sha=handle.sha, image_digest=DIGEST)

    monkeypatch.setattr(f"{prefix}.platform_builder.wait_for_build", _wait)


@pytest.mark.django_db
def test_successful_deploy_does_not_revert_edits_made_during_the_build(
    new_app, service, monkeypatch, settings,
):
    settings.PLATFORM_BASE_DOMAIN = None
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    _patch_build(monkeypatch, lambda: _concurrent_edit(new_app.id))

    with patch("api.services.application_deployment_service.ECSClient") as ecs_cls:
        ecs_cls.return_value.create_task_definition.return_value = "arn:task-def:1"
        ecs_cls.return_value.create_service.return_value = (
            f"arn:aws:ecs:us-east-1:{ACCOUNT_ID}:service/c/my-app-service"
        )
        service.deploy_application(new_app)

    new_app.refresh_from_db()
    assert new_app.status == "ACTIVE"
    assert new_app.deployment_url
    assert new_app.project_commit_hash == NEW_SHA
    assert new_app.envs == {"MODE": "edited"}
    assert new_app.name == "renamed"
    assert new_app.port == 9090


@pytest.mark.django_db
def test_failed_deploy_does_not_revert_edits_made_during_the_build(new_app, service, monkeypatch):
    def _fail_after_edit():
        _concurrent_edit(new_app.id)
        raise BuildError("npm ERR! missing script: build")

    _patch_build(monkeypatch, _fail_after_edit)

    with pytest.raises(BuildError):
        service.deploy_application(new_app)

    new_app.refresh_from_db()
    assert new_app.status == "FAILED"
    assert "missing script" in new_app.error_message
    assert new_app.project_commit_hash == NEW_SHA
    assert new_app.envs == {"MODE": "edited"}
    assert new_app.name == "renamed"
    assert new_app.port == 9090


# ── worker retry policy ─────────────────────────────────────────────────────

@pytest.mark.parametrize("error", [BuildError("build failed"), SourceFetchError("repo not found")])
def test_deterministic_build_failures_are_acked_not_retried(error, monkeypatch):
    from api.management.commands import run_worker

    ack, nack = MagicMock(), MagicMock()
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.ack_job", ack)
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.nack_job", nack)
    monkeypatch.setattr(run_worker, "execute_deploy_job", MagicMock(side_effect=error))

    run_worker.settle_deploy_job("app-1", {"action": "deploy"})

    ack.assert_called_once()
    nack.assert_not_called()


def test_transient_failures_are_still_retried(monkeypatch):
    from api.management.commands import run_worker

    ack, nack = MagicMock(), MagicMock()
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.ack_job", ack)
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.nack_job", nack)
    monkeypatch.setattr(run_worker, "execute_deploy_job", MagicMock(side_effect=ConnectionError("aws down")))

    run_worker.settle_deploy_job("app-1", {"action": "deploy"})

    nack.assert_called_once()
    ack.assert_not_called()


# ── customer-safe build config error ────────────────────────────────────────

@pytest.mark.django_db
def test_missing_builder_config_reaches_the_customer_as_a_fixed_message(
    new_app, service, monkeypatch, caplog,
):
    monkeypatch.setattr(
        "api.services.application_deployment_service.resolve_commit_sha",
        lambda application, ref=None: OLD_SHA,
    )
    monkeypatch.delenv("PLATFORM_BUILDER_CLUSTER", raising=False)
    monkeypatch.setattr(
        "api.services.application_deployment_service.platform_builder.start_build",
        lambda application, infrastructure, sha: platform_builder._env("PLATFORM_BUILDER_CLUSTER"),
    )

    with pytest.raises(BuildError):
        service.deploy_application(new_app)

    new_app.refresh_from_db()
    assert new_app.status == "FAILED"
    assert new_app.error_message == "Build service is temporarily unavailable"
    assert "PLATFORM_BUILDER" not in new_app.error_message
    assert "is not configured" in caplog.text


# ── app detail webhook status ───────────────────────────────────────────────

@pytest.mark.django_db
def test_app_detail_reports_webhook_state_without_the_secret(new_app):
    from django.utils import timezone

    from api.views.application import ApplicationDetailDeleteView

    req = SimpleNamespace(user=SimpleNamespace(id=new_app.user_id))
    before = ApplicationDetailDeleteView().get(req, pk=str(new_app.id)).data
    assert before["webhook_configured"] is False
    assert before["last_webhook_at"] is None
    assert before["last_webhook_result"] is None

    secret = new_app.issue_webhook_secret()
    new_app.last_webhook_at = timezone.now()
    new_app.last_webhook_result = "deployed"
    new_app.save(update_fields=["last_webhook_at", "last_webhook_result"])

    after = ApplicationDetailDeleteView().get(req, pk=str(new_app.id)).data
    assert after["webhook_configured"] is True
    assert after["last_webhook_result"] == "deployed"
    assert after["last_webhook_at"]
    assert secret not in str(after)
