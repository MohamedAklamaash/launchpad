# ruff: noqa: F811
"""Bitbucket Cloud webhook handling against payloads shaped as Atlassian documents them
(api/tests/fixtures/bitbucket/README.md says which parts are documented and which are guessed)."""
import hashlib
import hmac
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from rest_framework.test import APIRequestFactory

from api.sources.bitbucket import BitbucketSource
from api.tests.test_source_providers import (  # noqa: F401  (fixtures)
    make_app,
    preview_effects,
    previews_on,
    prod_mode_with_flag,
    queue,
    user,
)

FIXTURES = Path(__file__).parent / "fixtures" / "bitbucket"
FULL_SHA = "d3022fc0ca3d" + "0" * 28
URL = "https://bitbucket.org/user_name/repo_name"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def delivery(app, payload, event):
    from api.views.application import application_source_webhook

    body = json.dumps(payload).encode()
    digest = hmac.new(app.github_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    request = APIRequestFactory().post(
        f"/api/v1/webhooks/bitbucket/{app.id}/", data=body, content_type="application/json",
        HTTP_X_EVENT_KEY=event, HTTP_X_HUB_SIGNATURE=f"sha256={digest}", HTTP_X_HOOK_UUID="{hook}",
        HTTP_X_REQUEST_UUID="{request}", HTTP_X_ATTEMPT_NUMBER="1",
    )
    return application_source_webhook(request, provider="bitbucket", app_id=str(app.id))


def resolving_to(sha):
    return patch.object(BitbucketSource, "resolve_commit_sha", return_value=sha)


def test_the_documented_signature_test_vector_verifies():
    header = {"X-Hub-Signature": "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"}
    assert BitbucketSource().verify_signature(header, b"Hello World!", "It's a Secret to Everybody")
    assert not BitbucketSource().verify_signature(header, b"Hello World?", "It's a Secret to Everybody")


@pytest.mark.django_db
def test_a_documented_push_to_the_tracked_branch_deploys_its_full_hash(user, queue):
    app = make_app(user, "bitbucket", URL)

    response = delivery(app, fixture("repo_push_branch_updated"), "repo:push")

    assert response.status_code == 202, response.data
    app.refresh_from_db()
    assert app.project_commit_hash == "709d658dc5b6d6afcd46049c2f332ee3f515a67d"


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["repo_push_branch_deleted", "repo_push_tag", "repo_push_branch_created"])
def test_documented_deletes_tags_and_other_branches_do_not_deploy(user, queue, name):
    app = make_app(user, "bitbucket", URL)

    response = delivery(app, fixture(name), "repo:push")

    assert response.data["status"] == "ignored"
    queue.assert_not_called()


@pytest.mark.django_db
def test_documented_pull_request_lifecycle_opens_ignores_a_title_edit_and_closes(user, queue, previews_on, preview_effects):
    from api.models.pr_preview import PullRequestPreview

    app = make_app(user, "bitbucket", URL, branch="main", preview_deployments=True)

    with resolving_to(FULL_SHA):
        opened = delivery(app, fixture("pullrequest_created"), "pullrequest:created")
        edited = delivery(app, fixture("pullrequest_updated_title_only"), "pullrequest:updated")
        same_head = delivery(app, fixture("pullrequest_updated"), "pullrequest:updated")
    assert opened.status_code == 202, opened.data
    [preview] = PullRequestPreview.objects.filter(parent=app)
    assert preview.pr_number == 1 and preview.head_sha == FULL_SHA
    assert preview.pr_url == f"{URL}/pull-requests/1"
    assert edited.data["status"] == "ignored" and "does not build" in edited.data["reason"]
    assert same_head.data["status"] == "ignored"

    merged = delivery(app, fixture("pullrequest_fulfilled"), "pullrequest:fulfilled")
    assert merged.status_code == 200
    assert PullRequestPreview.objects.filter(parent=app).count() == 0


@pytest.mark.django_db
def test_an_update_with_a_new_head_commit_rebuilds_the_preview(user, queue, previews_on, preview_effects):
    from api.models.pr_preview import PullRequestPreview

    app = make_app(user, "bitbucket", URL, branch="main", preview_deployments=True)
    newer = "e" * 40
    updated = fixture("pullrequest_updated")
    updated["pullrequest"]["source"]["commit"]["hash"] = newer[:12]

    with resolving_to(FULL_SHA):
        delivery(app, fixture("pullrequest_created"), "pullrequest:created")
    with resolving_to(newer):
        response = delivery(app, updated, "pullrequest:updated")

    assert response.status_code == 202, response.data
    assert PullRequestPreview.objects.get(parent=app).head_sha == newer


@pytest.mark.django_db
def test_a_declined_pull_request_removes_the_preview(user, queue, previews_on, preview_effects):
    from api.models.pr_preview import PullRequestPreview

    app = make_app(user, "bitbucket", URL, branch="main", preview_deployments=True)
    with resolving_to(FULL_SHA):
        delivery(app, fixture("pullrequest_created"), "pullrequest:created")

    delivery(app, fixture("pullrequest_rejected"), "pullrequest:rejected")

    assert PullRequestPreview.objects.filter(parent=app).count() == 0


@pytest.mark.django_db
def test_a_pull_request_from_a_documented_fork_is_ignored(user, queue, previews_on, preview_effects):
    app = make_app(user, "bitbucket", URL, branch="main", preview_deployments=True)

    with resolving_to(FULL_SHA):
        response = delivery(app, fixture("pullrequest_created_from_fork"), "pullrequest:created")

    assert response.data["status"] == "ignored" and "fork" in response.data["reason"]
