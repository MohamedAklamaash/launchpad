import hashlib
import hmac
import json
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import redis
from rest_framework.test import APIRequestFactory
from shared.errors.exception import HttpError
from shared.ratelimit import quota as quota_mod
from shared.ratelimit.quota import QuotaExceeded, QuotaRule


class FakeRedis:
    def __init__(self):
        self.counts, self.ttls = {}, {}

    def pipeline(self):
        store, ops = self, []

        class Pipe:
            def incr(self, key):
                ops.append(("incr", key))

            def ttl(self, key):
                ops.append(("ttl", key))

            def execute(self):
                out = []
                for op, key in ops:
                    if op == "incr":
                        store.counts[key] = store.counts.get(key, 0) + 1
                        out.append(store.counts[key])
                    else:
                        out.append(store.ttls.get(key, -1))
                return out

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return Pipe()

    def expire(self, key, seconds):
        self.ttls[key] = seconds

    def decr(self, key):
        self.counts[key] -= 1


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(quota_mod, "_redis", lambda: fake)
    return fake


@pytest.fixture
def real_quota(monkeypatch, fake_redis, settings):
    from api.services import deploy_quota

    monkeypatch.setattr(deploy_quota, "charge", quota_mod.charge)
    settings.DEPLOY_QUOTA_PER_USER_PER_HOUR = 2
    settings.DEPLOY_QUOTA_PER_ORG_PER_HOUR = 3
    settings.PLATFORM_BUILD_MAX_PER_USER_PER_HOUR = 2
    settings.PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR = 3
    return fake_redis


USER = QuotaRule(action="deploy", scope="user", limit=2, noun="deploys")
ORG = QuotaRule(action="deploy", scope="org", limit=3, noun="deploys")


def test_quota_message_names_the_limit_scope_and_wait():
    assert str(QuotaExceeded(ORG, 61)) == (
        "Deploy quota reached: 3 deploys per hour for this organization. Try again in 2 minutes."
    )
    assert str(QuotaExceeded(USER, 30)).endswith("for your account. Try again in 1 minute.")


def test_user_quota_refuses_past_its_limit_with_the_window_remaining(fake_redis):
    subjects = {"user": "u1", "org": "o1"}
    quota_mod.charge([USER, ORG], subjects)
    quota_mod.charge([USER, ORG], subjects)

    with pytest.raises(QuotaExceeded) as exc:
        quota_mod.charge([USER, ORG], subjects)

    assert exc.value.rule is USER
    assert exc.value.retry_after == 3600
    assert fake_redis.counts["quota:deploy:user:u1"] == 2
    assert fake_redis.counts["quota:deploy:org:o1"] == 2


def test_org_quota_is_shared_by_members_and_refunds_the_user_charge(fake_redis):
    for user in ("a", "b", "c"):
        quota_mod.charge([USER, ORG], {"user": user, "org": "o1"})

    with pytest.raises(QuotaExceeded) as exc:
        quota_mod.charge([USER, ORG], {"user": "d", "org": "o1"})

    assert exc.value.rule is ORG
    assert fake_redis.counts["quota:deploy:user:d"] == 0


def test_a_zero_limit_or_a_missing_subject_is_not_charged(fake_redis):
    off = QuotaRule(action="deploy", scope="user", limit=0, noun="deploys")
    quota_mod.charge([off, ORG], {"user": "u1", "org": None})
    assert fake_redis.counts == {}


def test_redis_down_fails_closed(monkeypatch):
    def boom():
        raise redis.ConnectionError("down")

    monkeypatch.setattr(quota_mod, "_redis", boom)
    with pytest.raises(HttpError) as exc:
        quota_mod.charge([USER], {"user": "u1"})
    assert exc.value.status_code == 503


def test_a_wake_charges_deploys_but_not_builds(real_quota):
    from api.services.deploy_quota import charge_deploy_quota

    charge_deploy_quota(user_id="u1", organization_id="o1", builds=False)
    assert set(real_quota.counts) == {"quota:deploy:user:u1", "quota:deploy:org:o1"}

    charge_deploy_quota(user_id="u1", organization_id="o1", builds=True)
    assert real_quota.counts["quota:build:user:u1"] == 1


@pytest.fixture
def app_row(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
        is_mock=True, code="123456789012", is_cloud_authenticated=True,
    )
    app = Application.objects.create(
        user=user, infrastructure=infra, name="my-app", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="a" * 40, port=8080, alloted_cpu=256,
        alloted_memory=512, status="ACTIVE", github_webhook_secret="whsec-" + uuid.uuid4().hex,
    )
    return app


@pytest.mark.django_db
def test_deploy_view_answers_429_with_the_reason_and_retry_after(app_row, real_quota, monkeypatch):
    from api.views.application import ApplicationDeployView

    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_update_application",
        staticmethod(lambda *_a: True),
    )
    enqueue = MagicMock()
    monkeypatch.setattr("api.views.application.DeploymentQueue.enqueue_deployment", enqueue)
    request = SimpleNamespace(user=SimpleNamespace(id=app_row.user_id))

    statuses = [ApplicationDeployView().post(request, pk=str(app_row.id)) for _ in range(3)]

    assert [r.status_code for r in statuses] == [202, 202, 429]
    refused = statuses[-1]
    assert refused["Retry-After"] == "3600"
    body = dict(refused.data)
    assert body.pop("failure_hint")["code"] == "quota_exceeded"
    assert body == {
        "error": "Deploy quota reached: 2 deploys per hour for your account. Try again in 60 minutes.",
        "code": "quota_exceeded", "scope": "user", "action": "deploy", "limit": 2, "retry_after": 3600,
    }
    assert enqueue.call_count == 2


@pytest.mark.django_db
def test_webhook_push_over_the_org_quota_is_refused_and_can_be_redelivered(app_row, real_quota, monkeypatch):
    from api.views.application import application_github_webhook

    enqueue = MagicMock()
    monkeypatch.setattr("api.views.application.DeploymentQueue.enqueue_deployment", enqueue)
    released = MagicMock()
    monkeypatch.setattr("api.views.application._release_dedup_key", released)
    monkeypatch.setattr(
        "api.views.application.DeploymentQueue.get_redis",
        lambda: SimpleNamespace(set=lambda *a, **k: True),
    )
    real_quota.counts[f"quota:deploy:org:{app_row.organization_id}"] = 3

    body = json.dumps({"ref": "refs/heads/main", "after": "b" * 40}).encode()
    signature = "sha256=" + hmac.new(app_row.github_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    request = APIRequestFactory().post(
        f"/api/v1/webhooks/github/{app_row.id}/", data=body, content_type="application/json",
        HTTP_X_GITHUB_EVENT="push", HTTP_X_HUB_SIGNATURE_256=signature,
    )
    response = application_github_webhook(request, app_id=str(app_row.id))

    assert response.status_code == 429
    assert response.data["scope"] == "org"
    enqueue.assert_not_called()
    released.assert_called_once()


@pytest.mark.django_db
def test_rollback_is_never_refused_by_a_quota(app_row, real_quota, monkeypatch):
    from api.models.deployment import Deployment
    from api.services.deployment_snapshot import snapshot_env
    from api.views.application import ApplicationRollbackView

    keys, digest = snapshot_env(app_row.id, {})
    target = Deployment.objects.create(
        application=app_row, image_tag="my-app-abc123", commit_sha="c" * 40,
        tag_source=Deployment.TAG_SOURCE_RESOLVED_SHA, compute_type="ecs_fargate",
        env_keys=keys, env_values_hash=digest, attached_database_ids=[], cpu=256, memory=512, port=8080,
        status=Deployment.STATUS_SUCCEEDED, triggered_by=Deployment.TRIGGERED_BY_DEPLOY,
    )
    real_quota.counts[f"quota:deploy:user:{app_row.user_id}"] = 99
    real_quota.counts[f"quota:deploy:org:{app_row.organization_id}"] = 99
    monkeypatch.setattr("api.services.rollback_service.DeploymentLock.is_locked", lambda self, app_id: False)
    enqueue = MagicMock()
    monkeypatch.setattr("api.services.rollback_service.DeploymentQueue.enqueue_rollback", enqueue)
    request = SimpleNamespace(user=SimpleNamespace(id=app_row.user_id))

    response = ApplicationRollbackView().post(request, pk=str(app_row.id), deployment_id=str(target.id))

    assert response.status_code == 202
    enqueue.assert_called_once()


@pytest.mark.django_db
def test_waking_a_sleeping_app_over_the_deploy_quota_is_refused(app_row, real_quota, monkeypatch):
    from api.views.application import ApplicationWakeView

    app_row.is_sleeping = True
    app_row.save(update_fields=["is_sleeping"])
    real_quota.counts[f"quota:deploy:user:{app_row.user_id}"] = 2
    wake = MagicMock()
    view = ApplicationWakeView()
    monkeypatch.setattr(view.sleep_service, "wake_application", wake)
    request = SimpleNamespace(user=SimpleNamespace(id=app_row.user_id))

    response = view.post(request, pk=str(app_row.id))

    assert response.status_code == 429
    assert response.data["action"] == "deploy"
    wake.assert_not_called()
