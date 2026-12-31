import json
from unittest.mock import patch

import pytest
from aws.ecr import RETAINED_COMMIT_IMAGES, ECRClient


class _FakeClient:
    def __init__(self):
        self.lifecycle_calls = []

    def put_lifecycle_policy(self, **kwargs):
        self.lifecycle_calls.append(kwargs)
        return {}


class _FakeSession:
    def __init__(self, client):
        self._client = client

    def client(self, name, **kwargs):
        return self._client


def test_latest_is_protected_before_the_count_rule_runs():
    rules = ECRClient._lifecycle_policy()["rules"]
    protect = next(r for r in rules if "latest" in r["selection"].get("tagPrefixList", []))
    count = next(r for r in rules if r["selection"].get("tagPatternList") == ["*"])
    assert protect["rulePriority"] < count["rulePriority"]


def test_retention_keeps_more_than_one_image_so_rollback_has_a_target():
    rules = ECRClient._lifecycle_policy()["rules"]
    count = next(r for r in rules if r["selection"].get("tagPatternList") == ["*"])
    assert count["selection"]["countNumber"] == RETAINED_COMMIT_IMAGES
    assert RETAINED_COMMIT_IMAGES > 1


def test_lifecycle_policy_is_valid_json_when_sent():
    fake = _FakeClient()
    assert ECRClient(_FakeSession(fake)).ensure_lifecycle_policy("launchpad-abc") is True
    sent = json.loads(fake.lifecycle_calls[0]["lifecyclePolicyText"])
    assert [r["rulePriority"] for r in sent["rules"]] == sorted(
        r["rulePriority"] for r in sent["rules"]
    )


def test_lifecycle_failure_never_fails_a_deploy():
    class _Boom:
        def put_lifecycle_policy(self, **kwargs):
            raise RuntimeError("AccessDenied")

    assert ECRClient(_FakeSession(_Boom())).ensure_lifecycle_policy("launchpad-abc") is False


@pytest.mark.parametrize("url,expected", [
    ("123456789012.dkr.ecr.us-east-1.amazonaws.com/launchpad-abc", "launchpad-abc"),
    ("launchpad-abc", "launchpad-abc"),
    (None, None),
])
def test_repository_name_is_parsed_from_the_url(url, expected):
    assert ECRClient.repository_name_from_url(url) == expected


@pytest.fixture
def deploy_fixtures(schema_db):
    import uuid

    from api.mock.mock_session import MockSession
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.application_deployment_service import ApplicationDeploymentService

    user = User.objects.create(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t",
    )
    infra = Infrastructure.objects.create(
        id=uuid.uuid4(), user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
    )
    env = Environment.objects.create(
        id=uuid.uuid4(), infrastructure=infra,
        ecr_repository_url="123456789012.dkr.ecr.us-east-1.amazonaws.com/launchpad-abc",
        ecs_task_execution_role_arn="arn:aws:iam::123456789012:role/exec",
    )
    app = Application.objects.create(
        id=uuid.uuid4(), user=user, infrastructure=infra, name="my-app",
        project_remote_url="https://github.com/x/y", project_branch="main",
        project_commit_hash="", envs={}, port=8080,
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )
    session = MockSession(region="us-east-1", account_id="123456789012", infra_id=str(infra.id))
    return ApplicationDeploymentService(), session, app, env


def test_task_definition_pins_the_image_to_the_resolved_commit(deploy_fixtures):
    service, session, app, env = deploy_fixtures
    sha = "e" * 40

    with patch("api.services.application_deployment_service.ECSClient") as ecs_cls:
        service._create_task_definition(session, app, env, resolved_sha=sha)

    image = ecs_cls.return_value.create_task_definition.call_args.kwargs["image"]
    assert image.endswith(f":my-app-{sha}")
    assert not image.endswith(":my-app-latest")


def test_task_definition_falls_back_to_latest_without_a_resolved_commit(deploy_fixtures):
    service, session, app, env = deploy_fixtures

    with patch("api.services.application_deployment_service.ECSClient") as ecs_cls:
        service._create_task_definition(session, app, env, resolved_sha=None)

    image = ecs_cls.return_value.create_task_definition.call_args.kwargs["image"]
    assert image.endswith(":my-app-latest")


def test_creating_a_task_definition_applies_ecr_retention(deploy_fixtures):
    service, session, app, env = deploy_fixtures

    with patch("api.services.application_deployment_service.ECSClient"), \
            patch.object(ECRClient, "ensure_lifecycle_policy") as lifecycle:
        service._create_task_definition(session, app, env, resolved_sha="f" * 40)

    lifecycle.assert_called_once_with("launchpad-abc")
