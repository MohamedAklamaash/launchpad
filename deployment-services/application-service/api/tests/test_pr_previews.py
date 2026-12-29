"""Per-pull-request preview deployments, driven through the GitHub webhook, the teardown path, the TTL
reaper, the deploy worker entry point and the preview endpoints."""
import hashlib
import hmac
import json
import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone
from rest_framework.test import APIRequestFactory
from shared.ratelimit.quota import QuotaExceeded, QuotaRule

REPO = "https://github.com/acme/shop"


class FakeRedis:
    def __init__(self):
        self.keys = set()

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys.add(key)
        return True

    def delete(self, key):
        self.keys.discard(key)


@pytest.fixture(autouse=True)
def previews_on(settings):
    settings.PREVIEW_DEPLOYMENTS_ENABLED = True
    settings.PREVIEW_DEPLOYMENTS_MAX_CEILING = 10
    settings.PREVIEW_DEPLOYMENTS_TTL_HOURS = 72


@pytest.fixture
def side_effects():
    redis = FakeRedis()
    with patch("api.views.pr_preview_webhook.DeploymentQueue") as webhook_queue, \
         patch("api.services.pr_preview_service.DeploymentQueue") as service_queue, \
         patch("api.services.pr_preview_service.charge_preview_quota") as charge, \
         patch("api.services.application_service.DeploymentQueue") as delete_queue, \
         patch("api.services.application_service.DeploymentLock") as lock, \
         patch("api.services.pr_preview_service.ApplicationEventProducer"), \
         patch("api.services.application_service.ApplicationEventProducer"), \
         patch("api.services.custom_domain_routing.detach_custom_domains_for_application", return_value=[]), \
         patch("api.services.custom_domain_routing.notify_infrastructure_service_of_deleted_application"):
        webhook_queue.get_redis.return_value = redis
        lock.return_value.acquire.return_value = True
        yield MagicMock(enqueue=service_queue.enqueue_deployment, cleanup=delete_queue.enqueue_cleanup,
                        charge=charge, lock=lock)


@pytest.fixture
def parent(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(user=user, name="i", cloud_provider="aws", code="123456789012")
    return Application.objects.create(
        name="shop", user=user, infrastructure=infra, project_remote_url=REPO, project_branch="main",
        project_commit_hash="c" * 40, github_webhook_secret="whsec-" + uuid.uuid4().hex,
        preview_deployments=True, port=3000, dockerfile_path="docker/Dockerfile",
        alloted_cpu=2.0, alloted_memory=4.0, attached_database_ids=[str(uuid.uuid4())],
        envs={"API_KEY": "k", "DATABASE_URL": "postgres://prod/db", "CACHE": "redis://prod:6379", "LOG_LEVEL": "info"},
        runtime_refs=None,
    )


def pr_payload(number=7, action="opened", head_repo="acme/shop", head_repo_id=1, base_repo="acme/shop",
               base_repo_id=1, sha="a" * 40, ref="feature/x", base_ref="main", title="Add x", merged=False):
    return {
        "action": action, "number": number,
        "pull_request": {
            "number": number, "title": title, "merged": merged,
            "head": {"ref": ref, "sha": sha, "repo": {"full_name": head_repo, "id": head_repo_id} if head_repo else None},
            "base": {"ref": base_ref, "repo": {"full_name": base_repo, "id": base_repo_id}},
        },
    }


def deliver(parent, payload, event="pull_request", good_sig=True):
    from api.views.application import application_github_webhook

    body = json.dumps(payload).encode()
    secret = parent.github_webhook_secret
    sig = "sha256=" + (hmac.new(secret.encode(), body, hashlib.sha256).hexdigest() if good_sig else "0" * 64)
    request = APIRequestFactory().post(
        f"/api/v1/webhooks/github/{parent.id}/", data=body, content_type="application/json",
        HTTP_X_GITHUB_EVENT=event, HTTP_X_HUB_SIGNATURE_256=sig,
    )
    return application_github_webhook(request, app_id=str(parent.id))


def previews_of(parent):
    from api.models.pr_preview import PullRequestPreview

    return list(PullRequestPreview.objects.filter(parent=parent).select_related("application"))


@pytest.mark.django_db
def test_pull_request_with_a_bad_signature_is_refused(parent, side_effects):
    assert deliver(parent, pr_payload(), good_sig=False).status_code == 401
    assert previews_of(parent) == []


@pytest.mark.django_db
def test_a_pull_request_event_without_a_pull_request_is_a_bad_request(parent, side_effects):
    assert deliver(parent, {"ref": "refs/heads/main"}).status_code == 400
    assert previews_of(parent) == []


@pytest.mark.django_db
def test_opened_pull_request_queues_a_small_preview_in_the_same_infrastructure(parent, side_effects):
    response = deliver(parent, pr_payload())

    assert response.status_code == 202
    [preview] = previews_of(parent)
    app = preview.application
    assert app.name == "shop-pr-7"
    assert app.infrastructure_id == parent.infrastructure_id
    assert (app.project_branch, app.project_commit_hash) == ("feature/x", "a" * 40)
    assert (app.alloted_cpu, app.alloted_memory) == (0.25, 0.5)
    assert app.attached_database_ids == []
    assert (app.port, app.dockerfile_path) == (3000, "docker/Dockerfile")
    assert app.github_webhook_secret is None
    assert preview.pr_url == f"{REPO}/pull/7"
    assert preview.expires_at > timezone.now() + timedelta(hours=71)
    side_effects.enqueue.assert_called_once_with(str(app.id), str(app.infrastructure_id), source="webhook")
    parent.refresh_from_db()
    assert parent.last_webhook_result == "preview"


@pytest.mark.django_db
def test_previews_never_copy_database_connections_from_the_parent(parent, side_effects):
    deliver(parent, pr_payload())

    [preview] = previews_of(parent)
    assert preview.application.envs == {"API_KEY": "k", "LOG_LEVEL": "info"}
    assert preview.dropped_env_keys == ["CACHE", "DATABASE_URL"]


@pytest.mark.django_db
def test_a_non_production_database_is_attached_only_when_the_owner_chose_it(parent, side_effects):
    from api.models.database import Database
    from api.models.environment import Environment

    env = Environment.objects.create(infrastructure=parent.infrastructure)
    staging = Database.objects.create(
        environment=env, name="staging", engine="postgres", status="ACTIVE",
    )
    parent.preview_database_ids = [str(staging.id)]
    parent.save()

    deliver(parent, pr_payload())

    [preview] = previews_of(parent)
    assert preview.application.attached_database_ids == [str(staging.id)]


@pytest.mark.django_db
@pytest.mark.parametrize("payload", [
    pr_payload(head_repo="stranger/shop", head_repo_id=2),
    pr_payload(head_repo="acme/shop", head_repo_id=2),
    pr_payload(head_repo=None),
    pr_payload(base_repo="acme/other", head_repo="acme/other"),
    pr_payload(base_ref="release"),
    pr_payload(sha="not-a-sha"),
    pr_payload(ref="bad ref;rm"),
    pr_payload(ref="a/../../user"),
], ids=["fork", "same-name-other-id", "deleted-fork", "other-repo", "other-base-branch", "bad-sha", "bad-ref", "dot-dot-ref"])
def test_pull_requests_that_are_not_from_the_connected_repo_branch_are_ignored(parent, side_effects, payload):
    response = deliver(parent, payload)

    assert response.status_code == 200
    assert response.data["status"] == "ignored"
    assert previews_of(parent) == []
    side_effects.charge.assert_not_called()
    side_effects.enqueue.assert_not_called()


@pytest.mark.django_db
def test_nothing_is_built_when_the_platform_flag_or_the_app_toggle_is_off(parent, side_effects, settings):
    settings.PREVIEW_DEPLOYMENTS_ENABLED = False
    assert deliver(parent, pr_payload()).data["status"] == "ignored"
    settings.PREVIEW_DEPLOYMENTS_ENABLED = True
    parent.preview_deployments = False
    parent.save()
    assert deliver(parent, pr_payload(number=8)).data["status"] == "ignored"
    assert previews_of(parent) == []
    side_effects.enqueue.assert_not_called()


@pytest.mark.django_db
def test_the_cap_refuses_extra_previews_without_charging_quota(parent, side_effects):
    parent.preview_max_concurrent = 2
    parent.save()

    statuses = [deliver(parent, pr_payload(number=n)).data["status"] for n in (1, 2, 3)]

    assert statuses == ["accepted", "accepted", "ignored"]
    assert len(previews_of(parent)) == 2
    assert side_effects.charge.call_count == 2


@pytest.mark.django_db
def test_a_new_push_to_an_open_pull_request_redeploys_the_same_preview(parent, side_effects):
    deliver(parent, pr_payload())
    [first] = previews_of(parent)
    first.expires_at = timezone.now() + timedelta(hours=1)
    first.save()

    response = deliver(parent, pr_payload(action="synchronize", sha="b" * 40, title="Add x, fixed"))

    assert response.status_code == 202
    [preview] = previews_of(parent)
    assert preview.application_id == first.application_id
    assert preview.application.project_commit_hash == "b" * 40
    assert preview.pr_title == "Add x, fixed"
    assert preview.expires_at > timezone.now() + timedelta(hours=71)
    assert side_effects.enqueue.call_count == 2


@pytest.mark.django_db
def test_hitting_the_rate_limit_builds_nothing(parent, side_effects):
    rule = QuotaRule(action="preview", scope="app", limit=10, noun="preview deploys")
    side_effects.charge.side_effect = QuotaExceeded(rule, retry_after=120)

    response = deliver(parent, pr_payload())

    assert response.status_code == 429
    assert previews_of(parent) == []
    side_effects.enqueue.assert_not_called()


@pytest.mark.django_db
def test_closing_the_pull_request_removes_everything_the_preview_created(parent, side_effects):
    deliver(parent, pr_payload())
    [preview] = previews_of(parent)
    app = preview.application
    app.service_arn, app.target_group_arn = "arn:svc/shop-pr-7", "arn:tg/shop-pr-7"
    app.listener_rule_arn, app.task_definition_arn = "arn:rule", "arn:task"
    app.save()
    from api.models.deployment import Deployment
    Deployment.objects.create(
        application=app, image_tag="shop-pr-7-" + "a" * 40, commit_sha="a" * 40, tag_source="resolved_sha",
        compute_type="ecs_fargate", env_keys=[], env_values_hash="h", cpu=0.25, memory=0.5, port=3000,
        status="SUCCEEDED", triggered_by="DEPLOY",
    )

    response = deliver(parent, pr_payload(action="closed", merged=True))

    assert response.data["status"] == "removed"
    assert previews_of(parent) == []
    from api.models.application import Application
    assert not Application.objects.filter(id=app.id).exists()
    assert Application.objects.filter(id=parent.id).exists()
    job = side_effects.cleanup.call_args.kwargs
    assert (job["service_arn"], job["target_group_arn"]) == ("arn:svc/shop-pr-7", "arn:tg/shop-pr-7")
    assert job["preview_leftovers"]["log_group"] == "/ecs/shop-pr-7-task"
    assert set(job["preview_leftovers"]["image_tags"]) == {
        "shop-pr-7-" + "a" * 40, "shop-pr-7-" + "a" * 12, "shop-pr-7-latest",
    }


@pytest.mark.django_db
def test_closing_a_pull_request_with_no_preview_is_a_no_op(parent, side_effects):
    assert deliver(parent, pr_payload(action="closed")).data["status"] == "ignored"


@pytest.mark.django_db
def test_closing_still_removes_the_preview_when_previews_were_switched_off(parent, side_effects, settings):
    deliver(parent, pr_payload())
    settings.PREVIEW_DEPLOYMENTS_ENABLED = False

    assert deliver(parent, pr_payload(action="closed")).data["status"] == "removed"
    assert previews_of(parent) == []


@pytest.mark.django_db
def test_closing_during_a_deploy_leaves_the_preview_for_the_reaper(parent, side_effects):
    deliver(parent, pr_payload())
    side_effects.lock.return_value.acquire.return_value = False

    response = deliver(parent, pr_payload(action="closed"))

    assert response.data["status"] == "removed"
    [preview] = previews_of(parent)
    assert preview.expires_at <= timezone.now()


@pytest.mark.django_db
def test_deleting_the_parent_removes_its_previews_first(parent, side_effects):
    from api.models.application import Application
    from api.services.application_service import ApplicationService

    deliver(parent, pr_payload(number=1))
    deliver(parent, pr_payload(number=2))
    service = ApplicationService()

    service._teardown_previews(parent)
    service.teardown_application(parent)

    assert Application.objects.filter(infrastructure=parent.infrastructure).count() == 0


@pytest.mark.django_db
def test_nuke_removes_previews_before_their_parent(parent, side_effects):
    from api.models.application import Application
    from api.services.application_service import ApplicationService

    deliver(parent, pr_payload(number=1))

    with patch("api.services.application_service.ApplicationCleanupService.cleanup_application"):
        result = ApplicationService().nuke_applications_for_infrastructure(str(parent.infrastructure_id))

    assert result["errors"] == []
    assert Application.objects.filter(infrastructure=parent.infrastructure).count() == 0


@pytest.mark.django_db
def test_the_reaper_removes_only_expired_previews(parent, side_effects):
    from api.services.pr_preview_service import reap_due_previews

    deliver(parent, pr_payload(number=1))
    deliver(parent, pr_payload(number=2))
    old = previews_of(parent)[0]
    old.expires_at = timezone.now() - timedelta(minutes=1)
    old.save()
    kept = next(p for p in previews_of(parent) if p.id != old.id)

    outcome = reap_due_previews()

    assert outcome == {"removed": 1, "deferred": 0, "failed": 0}
    assert [p.id for p in previews_of(parent)] == [kept.id]


@pytest.mark.django_db
def test_the_reaper_defers_a_preview_whose_deploy_is_running(parent, side_effects):
    from api.services.pr_preview_service import reap_due_previews

    deliver(parent, pr_payload())
    previews_of(parent)[0].__class__.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    side_effects.lock.return_value.acquire.return_value = False

    assert reap_due_previews() == {"removed": 0, "deferred": 1, "failed": 0}
    assert len(previews_of(parent)) == 1


@pytest.mark.django_db
def test_the_reaper_removes_every_preview_once_the_toggle_or_flag_goes_off(parent, side_effects, settings):
    from api.services.pr_preview_service import reap_due_previews

    deliver(parent, pr_payload(number=1))
    assert reap_due_previews()["removed"] == 0
    parent.preview_deployments = False
    parent.save()
    assert reap_due_previews()["removed"] == 1

    parent.preview_deployments = True
    parent.save()
    deliver(parent, pr_payload(number=2))
    settings.PREVIEW_DEPLOYMENTS_ENABLED = False
    assert reap_due_previews()["removed"] == 1


@pytest.mark.django_db
def test_a_queued_preview_deploy_is_dropped_once_previews_are_off(parent, side_effects, settings):
    from api.management.commands.run_worker import execute_deploy_job

    deliver(parent, pr_payload())
    [preview] = previews_of(parent)
    settings.PREVIEW_DEPLOYMENTS_ENABLED = False

    with patch("api.services.application_deployment_service.ApplicationDeploymentService.deploy_application") as deploy, \
         patch("api.services.deployment_queue.DeploymentQueue.ack_job") as ack:
        execute_deploy_job(str(preview.application_id), {"app_id": str(preview.application_id)})

    deploy.assert_not_called()
    ack.assert_called_once()


@pytest.mark.django_db
def test_a_preview_deploy_re_reads_the_parents_variables_and_comments_once_deployed(parent, side_effects):
    from api.management.commands.run_worker import execute_deploy_job

    deliver(parent, pr_payload())
    [preview] = previews_of(parent)
    parent.envs = {"API_KEY": "rotated", "MONGO_URI": "mongodb://prod"}
    parent.save()

    with patch("api.services.application_deployment_service.ApplicationDeploymentService.deploy_application",
               return_value="https://x/shop-pr-7"), \
         patch("api.services.deployment_queue.DeploymentQueue.ack_job"), \
         patch("api.management.commands.run_worker.post_preview_comment") as comment:
        execute_deploy_job(str(preview.application_id), {"app_id": str(preview.application_id)})

    preview.application.refresh_from_db()
    assert preview.application.envs == {"API_KEY": "rotated"}
    comment.assert_called_once()


def deployed_preview(parent, side_effects, mock_infra=False):
    deliver(parent, pr_payload())
    [preview] = previews_of(parent)
    app = preview.application
    app.deployment_url = "https://shop-pr-7.example.test"
    app.save()
    parent.infrastructure.is_mock = mock_infra
    parent.infrastructure.save()
    return app


@pytest.mark.django_db
def test_the_pull_request_gets_one_comment_with_the_owners_token(parent, side_effects):
    from api.services.pr_preview_comment import post_preview_comment

    app = deployed_preview(parent, side_effects)
    response = MagicMock(status_code=201)
    response.json.return_value = {"id": 99}

    with patch("api.services.pr_preview_comment.get_github_token_for_application", return_value="tok") as token, \
         patch("api.services.pr_preview_comment.requests.post", return_value=response) as post:
        post_preview_comment(app)
        post_preview_comment(app)

    token.assert_called_once()
    assert token.call_args.args[0].id == parent.id
    post.assert_called_once()
    assert post.call_args.args[0] == "https://api.github.com/repos/acme/shop/issues/7/comments"
    assert "https://shop-pr-7.example.test" in post.call_args.kwargs["json"]["body"]
    assert previews_of(parent)[0].comment_id == 99


@pytest.mark.django_db
@pytest.mark.parametrize("failure", ["no-token", "http-error", "network", "mock-infra"])
def test_failing_to_comment_never_raises(parent, side_effects, failure):
    from api.services.pr_preview_comment import post_preview_comment

    app = deployed_preview(parent, side_effects, mock_infra=failure == "mock-infra")
    token = None if failure == "no-token" else "tok"
    post = MagicMock(return_value=MagicMock(status_code=403))
    if failure == "network":
        post.side_effect = ConnectionError("down")

    with patch("api.services.pr_preview_comment.get_github_token_for_application", return_value=token), \
         patch("api.services.pr_preview_comment.requests.post", post):
        post_preview_comment(app)

    assert previews_of(parent)[0].comment_id is None
    if failure in ("no-token", "mock-infra"):
        post.assert_not_called()


def test_leftover_cleanup_deletes_only_the_exact_log_group_and_tags():
    from api.services.pr_preview_leftovers import delete_preview_leftovers

    session = MagicMock()
    logs = session.client.return_value
    logs.exceptions.ResourceNotFoundException = type("ResourceNotFoundException", (Exception,), {})
    environment = MagicMock(ecr_repository_url="123456789012.dkr.ecr.us-east-1.amazonaws.com/launchpad-ab12")

    delete_preview_leftovers(session, environment, {"log_group": "/ecs/shop-pr-7-task", "image_tags": ["shop-pr-7-latest"]})

    logs.delete_log_group.assert_called_once_with(logGroupName="/ecs/shop-pr-7-task")
    logs.batch_delete_image.assert_called_once_with(
        repositoryName="launchpad-ab12", imageIds=[{"imageTag": "shop-pr-7-latest"}],
    )


def test_leftover_cleanup_never_raises_and_one_failure_does_not_skip_the_other():
    from api.services.pr_preview_leftovers import delete_preview_leftovers

    session = MagicMock()
    client = session.client.return_value
    client.exceptions.ResourceNotFoundException = type("ResourceNotFoundException", (Exception,), {})
    client.exceptions.RepositoryNotFoundException = type("RepositoryNotFoundException", (Exception,), {})
    client.delete_log_group.side_effect = RuntimeError("AccessDenied")
    client.batch_delete_image.side_effect = RuntimeError("AccessDenied")
    environment = MagicMock(ecr_repository_url="123456789012.dkr.ecr.us-east-1.amazonaws.com/launchpad-ab12")

    delete_preview_leftovers(session, environment, {"log_group": "/ecs/shop-pr-7-task", "image_tags": ["shop-pr-7-latest"]})

    client.delete_log_group.assert_called_once()
    client.batch_delete_image.assert_called_once()


@pytest.mark.django_db
def test_enabling_previews_needs_the_platform_flag_and_a_sane_cap(parent, settings):
    from api.services.pr_preview_settings import apply_preview_settings

    settings.PREVIEW_DEPLOYMENTS_ENABLED = False
    with pytest.raises(ValueError, match="not enabled on this platform"):
        apply_preview_settings(parent, {"preview_deployments": True}, lambda ids: ids)
    settings.PREVIEW_DEPLOYMENTS_ENABLED = True
    for bad in (0, 11, "3", True):
        with pytest.raises(ValueError, match="preview_max_concurrent"):
            apply_preview_settings(parent, {"preview_max_concurrent": bad}, lambda ids: ids)
    assert apply_preview_settings(parent, {"preview_max_concurrent": 5}, lambda ids: ids) == ["preview_max_concurrent"]


@pytest.mark.django_db
def test_previews_are_listed_under_the_parent_not_among_applications(parent, side_effects):
    from api.services.application_service import ApplicationService
    from api.views.pr_previews import pr_preview_list

    deliver(parent, pr_payload())
    [preview] = previews_of(parent)

    with patch("api.views.pr_previews.orgs_enabled", return_value=False), \
         patch("api.views.pr_previews.InfrastructurePermissions.can_view_application", return_value=True):
        request = APIRequestFactory().get(f"/api/v1/applications/{parent.id}/previews/")
        request.user = parent.user
        listed = pr_preview_list(request, app_id=parent.id)

    assert listed.status_code == 200
    assert [(p["pr_number"], p["application_id"], p["pr_url"]) for p in listed.data] == [
        (7, str(preview.application_id), f"{REPO}/pull/7"),
    ]
    with patch("api.services.application_service.orgs_enabled", return_value=False), \
         patch("api.services.application_service.InfrastructurePermissions.can_view_application", return_value=True):
        names = [a.name for a in ApplicationService().get_user_applications(parent.user_id, str(parent.infrastructure_id))]
    assert names == ["shop"]


@pytest.mark.django_db
def test_deleting_a_preview_by_hand_removes_it(parent, side_effects):
    from api.views.pr_previews import pr_preview_delete

    deliver(parent, pr_payload())
    [preview] = previews_of(parent)

    with patch("api.views.pr_previews.orgs_enabled", return_value=False), \
         patch("api.views.pr_previews.InfrastructurePermissions.can_update_application", return_value=True):
        request = APIRequestFactory().delete("/x")
        request.user = parent.user
        response = pr_preview_delete(request, app_id=parent.id, preview_id=preview.application_id)

    assert response.status_code == 204
    assert previews_of(parent) == []


@pytest.fixture
def quota_redis(monkeypatch):
    from shared.ratelimit import quota as quota_mod

    from api.services import deploy_quota
    from api.tests.test_deploy_quota import FakeRedis as QuotaRedis

    fake = QuotaRedis()
    monkeypatch.setattr(quota_mod, "_redis", lambda: fake)
    monkeypatch.setattr(deploy_quota, "charge", quota_mod.charge)
    return fake


def test_a_preview_storm_hits_the_per_application_limit_before_the_organization_quota(quota_redis, settings):
    from api.services import deploy_quota

    settings.PREVIEW_DEPLOYS_PER_APP_PER_HOUR = 3
    settings.DEPLOY_QUOTA_PER_ORG_PER_HOUR = 60
    settings.PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR = 40
    app_id, org_id = uuid.uuid4(), uuid.uuid4()

    with patch.object(deploy_quota, "require_running"):
        for _ in range(3):
            deploy_quota.charge_preview_quota(application_id=app_id, organization_id=org_id)
        with pytest.raises(QuotaExceeded) as exc:
            deploy_quota.charge_preview_quota(application_id=app_id, organization_id=org_id)

    assert exc.value.rule.scope == "app"
    assert "for this application" in str(exc.value)
    assert quota_redis.counts[f"quota:build:org:{org_id}"] == 3
