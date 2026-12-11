"""The default app URL comes from a CDN in the customer's account: application-service stores
its domain and origin-verify value from environment.updated, builds https://<domain>/<slug>,
moves older http://<alb_dns>/<slug> URLs over, and makes every ALB path rule require the
CDN's header."""
import os
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ALB = "lp-abc-alb-1.us-east-1.elb.amazonaws.com"
CDN = "d1234567890abc.cloudfront.net"


@pytest.fixture
def infra_env(schema_db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
    infra = Infrastructure.objects.create(
        id=uuid.uuid4(), user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
        max_cpu=1024, max_memory=512,
    )
    env = Environment.objects.create(id=uuid.uuid4(), infrastructure=infra, alb_dns=ALB)
    return user, infra, env


def _app(user, infra, name, url):
    from api.models.application import Application

    return Application.objects.create(
        user=user, infrastructure=infra, name=name, project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="abc123", deployment_url=url,
    )


def test_deployment_url_prefers_the_app_domain():
    from api.services.deployment_naming import DeploymentNamingMixin

    app = SimpleNamespace(name="Orders API")
    naming = DeploymentNamingMixin()
    assert naming._generate_deployment_url(app, SimpleNamespace(app_domain=CDN, alb_dns=ALB)) == \
        f"https://{CDN}/orders-api"
    assert naming._generate_deployment_url(app, SimpleNamespace(app_domain=None, alb_dns=ALB)) == \
        f"http://{ALB}/orders-api"


@pytest.mark.django_db
def test_existing_alb_urls_move_to_the_app_domain(infra_env):
    from api.messaging.consumers.environment import EnvironmentEventConsumer

    user, infra, env = infra_env
    old = _app(user, infra, "orders", f"http://{ALB}/orders")
    custom = _app(user, infra, "billing", "https://billing.example.com")
    env.app_domain = CDN
    env.save()

    EnvironmentEventConsumer._move_app_urls_to_app_domain(env)

    old.refresh_from_db()
    custom.refresh_from_db()
    assert old.deployment_url == f"https://{CDN}/orders"
    assert custom.deployment_url == "https://billing.example.com"


@pytest.mark.django_db
def test_no_app_domain_leaves_urls_alone(infra_env):
    from api.messaging.consumers.environment import EnvironmentEventConsumer

    user, infra, env = infra_env
    old = _app(user, infra, "orders", f"http://{ALB}/orders")
    EnvironmentEventConsumer._move_app_urls_to_app_domain(env)
    old.refresh_from_db()
    assert old.deployment_url == f"http://{ALB}/orders"


@pytest.mark.parametrize("secret", [None, "s3cr3t"])
def test_path_rule_requires_the_cdn_header_when_the_environment_has_one(monkeypatch, secret):
    from aws.alb import ORIGIN_VERIFY_HEADER, ALBClient

    monkeypatch.setitem(os.environ, "ALB_RULE_PROPAGATION_DELAY", "0")
    session = MagicMock()
    elbv2 = session.client.return_value
    elbv2.describe_rules.return_value = {"Rules": []}
    elbv2.create_rule.return_value = {"Rules": [{"RuleArn": "arn:rule"}]}
    ALBClient(session).create_listener_rule("arn:listener", "arn:tg", ["/a", "/a/*"], 1, origin_verify=secret)

    conditions = elbv2.create_rule.call_args.kwargs["Conditions"]
    assert conditions[0] == {"Field": "path-pattern", "Values": ["/a", "/a/*"]}
    if secret:
        assert conditions[1] == {
            "Field": "http-header",
            "HttpHeaderConfig": {"HttpHeaderName": ORIGIN_VERIFY_HEADER, "Values": [secret]},
        }
    else:
        assert len(conditions) == 1
