import uuid

import pytest
from shared.enums.orchestrator import ComputeType

from api.common.host_url import app_host_url


@pytest.fixture
def make_app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(compute_type=ComputeType.ECS_FARGATE, infra_overrides=None, app_overrides=None):
        user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
        infra_defaults = {
            "dns_label": "0123456789abcdef", "tls_status": "ISSUED",
            "dns_synced": True, "https_ready": True,
        }
        infra_defaults.update(infra_overrides or {})
        infra = Infrastructure.objects.create(
            id=uuid.uuid4(), user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
            compute_type=compute_type, **infra_defaults,
        )
        app_defaults = {
            "name": "my-app", "status": "ACTIVE",
            "host_forward_rule_arn": "arn:aws:elasticloadbalancing:::listener-rule/x",
        }
        app_defaults.update(app_overrides or {})
        return Application.objects.create(
            id=uuid.uuid4(), user=user, infrastructure=infra,
            project_remote_url="https://github.com/x/y", project_branch="main",
            project_commit_hash="", envs={}, port=8080,
            alloted_cpu=256, alloted_memory=512, attached_database_ids=[], **app_defaults,
        )
    return _make


@pytest.fixture(autouse=True)
def platform_domain(settings):
    settings.PLATFORM_BASE_DOMAIN = "launchpad.aklamaash.me"


def test_host_url_live_when_every_leg_is_satisfied(make_app):
    app = make_app()
    host_url, status = app_host_url(app)
    assert host_url == "https://my-app.0123456789abcdef.launchpad.aklamaash.me"
    assert status is None


def test_host_url_null_without_platform_domain(make_app, settings):
    settings.PLATFORM_BASE_DOMAIN = None
    app = make_app()
    assert app_host_url(app) == (None, "platform_domain_unconfigured")


def test_host_url_null_without_dns_label(make_app):
    app = make_app(infra_overrides={"dns_label": None})
    assert app_host_url(app) == (None, "dns_label_not_minted")


def test_host_url_null_when_tls_not_issued(make_app):
    app = make_app(infra_overrides={"tls_status": "PENDING"})
    assert app_host_url(app) == (None, "tls_not_issued")


def test_host_url_null_when_tls_failed(make_app):
    app = make_app(infra_overrides={"tls_status": "FAILED"})
    assert app_host_url(app) == (None, "tls_not_issued")


def test_host_url_null_when_dns_not_synced(make_app):
    app = make_app(infra_overrides={"dns_synced": False})
    assert app_host_url(app) == (None, "dns_not_synced")


def test_host_url_null_when_https_not_applied(make_app):
    app = make_app(infra_overrides={"https_ready": False})
    assert app_host_url(app) == (None, "https_listener_not_applied")


def test_host_url_null_when_app_has_no_host_forward_rule_yet(make_app):
    app = make_app(app_overrides={"host_forward_rule_arn": None})
    assert app_host_url(app) == (None, "host_route_not_applied")


def test_host_url_null_when_slug_is_not_hostname_safe(make_app):
    app = make_app(app_overrides={"name": "my.app"})
    assert app_host_url(app) == (None, "slug_not_hostname_safe")


def test_host_url_live_for_eks_when_host_route_applied(make_app):
    app = make_app(
        compute_type=ComputeType.EKS,
        app_overrides={"host_forward_rule_arn": None, "host_route_applied": True},
    )
    host_url, status = app_host_url(app)
    assert host_url == "https://my-app.0123456789abcdef.launchpad.aklamaash.me"
    assert status is None


def test_host_url_null_for_eks_when_host_route_not_applied(make_app):
    app = make_app(
        compute_type=ComputeType.EKS,
        app_overrides={"host_forward_rule_arn": "arn:not-relevant-for-eks", "host_route_applied": False},
    )
    assert app_host_url(app) == (None, "host_route_not_applied")


@pytest.mark.parametrize("status", ["CREATED", "BUILDING", "PUSHING_IMAGE", "DEPLOYING", "SLEEPING", "FAILED"])
def test_host_url_null_when_application_is_not_active(make_app, status):
    app = make_app(app_overrides={"status": status})
    host_url, reason = app_host_url(app)
    assert host_url is None
    assert reason == f"application_not_active_{status.lower()}"


def test_host_url_live_when_application_is_active(make_app):
    app = make_app(app_overrides={"status": "ACTIVE"})
    host_url, reason = app_host_url(app)
    assert host_url is not None
    assert reason is None


def test_deployment_url_field_is_independent_of_host_url_gating(make_app):
    app = make_app(infra_overrides={"tls_status": "FAILED"})
    app.deployment_url = "http://alb.example.com/my-app"
    app.save()
    assert app.deployment_url == "http://alb.example.com/my-app"
    assert app_host_url(app) == (None, "tls_not_issued")
