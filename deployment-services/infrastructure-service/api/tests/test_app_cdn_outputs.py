"""The default app URL: a CDN in the customer's own account (AWS: CloudFront) whose domain,
distribution and origin-verify value land on the Environment and travel to
application-service in environment.updated. Demo infrastructures get the same shape."""
import re
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.services import terraform_worker as tw_mod
from api.services.terraform_worker import TerraformWorker

pytestmark = pytest.mark.django_db

_CAPTURE = {}


@pytest.fixture(autouse=True)
def _dev(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(tw_mod.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(tw_mod, "is_dev_mode", lambda *_a, **_k: True)
    monkeypatch.setattr("api.cloud_providers.aws.authenticate.is_dev_mode", lambda *_a, **_k: True)
    _CAPTURE["on_commit"] = django_capture_on_commit_callbacks


def _infra(policy_version, compute="ecs_fargate"):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="aws", compute_type=compute,
        max_cpu=4, max_memory=8, code="222222222222", region="us-east-1",
        organization_id=uuid.uuid4(), is_cloud_authenticated=True, policy_version=policy_version,
    )
    Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
    infra.refresh_from_db()
    env = Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra, env


def _provision(infra):
    published = []
    thread = MagicMock(side_effect=lambda target, kwargs, daemon: MagicMock(
        start=lambda: published.append(kwargs)))
    with patch.object(TerraformWorker, "_exec_tf", side_effect=AssertionError("no terraform in demo")), \
            patch("api.messaging.producer.producer.infra_producer", MagicMock()), \
            patch.object(tw_mod, "request_dns_reconcile"), patch.object(tw_mod, "ensure_certificate"), \
            patch.object(tw_mod.threading, "Thread", thread), \
            _CAPTURE["on_commit"](execute=True):
        TerraformWorker.provision(str(infra.id))
    return published


def test_v12_infrastructure_gets_a_cloudfront_domain_and_publishes_it():
    infra, env = _infra(policy_version=14)
    published = _provision(infra)

    env.refresh_from_db()
    assert re.fullmatch(r"d[0-9a-f]{13}\.cloudfront\.net", env.app_domain)
    assert re.fullmatch(r"E[0-9A-F]{13}", env.cdn_distribution_id)
    assert len(env.origin_verify_secret) == 48
    assert published[0]["app_domain"] == env.app_domain
    assert published[0]["origin_verify_secret"] == env.origin_verify_secret
    assert "origin_verify" not in env.logs.replace("origin_verify_header", "")


@pytest.mark.parametrize("policy_version, compute", [(12, "ecs_fargate"), (13, "ecs_fargate"), (None, "ecs_fargate"), (14, "eks")])
def test_no_cdn_before_the_v12_grants_or_off_ecs(policy_version, compute):
    infra, env = _infra(policy_version=policy_version, compute=compute)
    published = _provision(infra)

    env.refresh_from_db()
    assert env.app_domain is None and env.origin_verify_secret is None
    assert published[0]["app_domain"] is None
