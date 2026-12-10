import hashlib
import hmac
import json
import uuid
from unittest.mock import patch
from urllib.parse import urlencode

import pytest
from rest_framework.test import APIRequestFactory


@pytest.fixture
def app_row(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    u = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=u, name="i", cloud_provider="aws", max_cpu=1, max_memory=1, code="123456789012"
    )
    secret = "whsec-" + uuid.uuid4().hex
    app = Application.objects.create(
        name="a", user=u, infrastructure=infra, project_remote_url="r",
        project_branch="main", project_commit_hash="c", github_webhook_secret=secret,
    )
    return app, secret


def _post(app_id, raw_body, content_type, secret, event="push", good_sig=True, delivery=None):
    from api.views.application import application_github_webhook

    body = raw_body.encode() if isinstance(raw_body, str) else raw_body
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not good_sig:
        sig = "sha256=" + "0" * 64
    req = APIRequestFactory().post(
        f"/api/v1/webhooks/github/{app_id}/", data=body, content_type=content_type,
        HTTP_X_GITHUB_EVENT=event, HTTP_X_HUB_SIGNATURE_256=sig,
        **({"HTTP_X_GITHUB_DELIVERY": delivery} if delivery else {}),
    )
    return application_github_webhook(req, app_id=str(app_id))


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_json_push_deploys(mock_enqueue, app_row):
    app, secret = app_row
    resp = _post(app.id, json.dumps({"ref": "refs/heads/main"}), "application/json", secret)
    assert resp.status_code == 202
    mock_enqueue.assert_called_once()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_form_urlencoded_push_deploys(mock_enqueue, app_row):
    app, secret = app_row
    body = urlencode({"payload": json.dumps({"ref": "refs/heads/main"})})
    resp = _post(app.id, body, "application/x-www-form-urlencoded", secret)
    assert resp.status_code == 202
    mock_enqueue.assert_called_once()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_forged_signature_is_rejected(mock_enqueue, app_row):
    app, secret = app_row
    resp = _post(app.id, json.dumps({"ref": "refs/heads/main"}), "application/json", secret, good_sig=False)
    assert resp.status_code == 401
    mock_enqueue.assert_not_called()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_push_to_untracked_branch_ignored(mock_enqueue, app_row):
    app, secret = app_row
    resp = _post(app.id, json.dumps({"ref": "refs/heads/feature"}), "application/json", secret)
    assert resp.status_code == 200
    assert resp.data["status"] == "ignored"
    mock_enqueue.assert_not_called()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_malformed_form_payload_is_400_not_500(mock_enqueue, app_row):
    app, secret = app_row
    body = urlencode({"payload": '"a bare string, not an object"'})
    resp = _post(app.id, body, "application/x-www-form-urlencoded", secret)
    assert resp.status_code == 400
    mock_enqueue.assert_not_called()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_empty_tracked_branch_ignores_instead_of_deploying_every_branch(mock_enqueue, app_row):
    app, secret = app_row
    app.project_branch = ""
    app.save(update_fields=["project_branch"])
    resp = _post(app.id, json.dumps({"ref": "refs/heads/whatever"}), "application/json", secret)
    assert resp.status_code == 200
    assert "no tracked branch" in resp.data["reason"]
    mock_enqueue.assert_not_called()


# ── commit SHA tracking ───────────────────────────────────────────────────────
#
# project_commit_hash used to be written once at app creation and never advanced, so every
# webhook rebuild checked out the same commit and produced an identical image tag. Rollback
# had nothing to distinguish one deploy from another.

@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_push_advances_the_tracked_commit(mock_enqueue, app_row):
    app, secret = app_row
    sha = "b" * 40
    resp = _post(
        app.id, json.dumps({"ref": "refs/heads/main", "after": sha}),
        "application/json", secret,
    )
    assert resp.status_code == 202
    app.refresh_from_db()
    assert app.project_commit_hash == sha


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_push_to_another_branch_does_not_advance_the_commit(mock_enqueue, app_row):
    """The branch gate runs first; a push to an untracked branch must not move the pointer
    for the branch this app actually deploys."""
    app, secret = app_row
    resp = _post(
        app.id, json.dumps({"ref": "refs/heads/feature", "after": "c" * 40}),
        "application/json", secret,
    )
    assert resp.status_code == 200
    app.refresh_from_db()
    assert app.project_commit_hash == "c"


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
@pytest.mark.parametrize("after", [None, "", "not-a-sha", "b" * 39, 12345])
def test_unusable_after_field_still_deploys(mock_enqueue, app_row, after):
    """A malformed SHA must not break the deploy — the build falls back to the branch."""
    app, secret = app_row
    payload = {"ref": "refs/heads/main"}
    if after is not None:
        payload["after"] = after
    resp = _post(app.id, json.dumps(payload), "application/json", secret)
    assert resp.status_code == 202
    mock_enqueue.assert_called_once()
    app.refresh_from_db()
    assert app.project_commit_hash == "c"


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_advancing_the_commit_touches_no_other_field(mock_enqueue, app_row):
    """The view reads `app` before the dedup check, so a save() would write back a stale
    copy of every other column."""
    app, secret = app_row
    app.status = "ACTIVE"
    app.save(update_fields=["status"])

    _post(app.id, json.dumps({"ref": "refs/heads/main", "after": "d" * 40}),
          "application/json", secret)

    app.refresh_from_db()
    assert app.project_commit_hash == "d" * 40
    assert app.status == "ACTIVE"


class _FakeRedis:
    def __init__(self):
        self.keys = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        return True

    def delete(self, key):
        self.keys.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch):
    from api.views.application import DeploymentQueue

    redis = _FakeRedis()
    monkeypatch.setattr(DeploymentQueue, "get_redis", staticmethod(lambda: redis))
    return redis


@pytest.mark.django_db
def test_failed_enqueue_releases_the_dedup_key_so_redelivery_deploys(app_row, fake_redis):
    app, secret = app_row
    body = json.dumps({"ref": "refs/heads/main", "after": "e" * 40})

    with patch("api.views.application.DeploymentQueue.enqueue_deployment", side_effect=RuntimeError("down")):
        first = _post(app.id, body, "application/json", secret, delivery="d-1")
    assert first.status_code == 500
    assert fake_redis.keys == {}

    with patch("api.views.application.DeploymentQueue.enqueue_deployment") as enqueue:
        second = _post(app.id, body, "application/json", secret, delivery="d-1")
    assert second.status_code == 202
    enqueue.assert_called_once()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_successful_delivery_is_still_deduplicated(mock_enqueue, app_row, fake_redis):
    app, secret = app_row
    body = json.dumps({"ref": "refs/heads/main", "after": "e" * 40})

    _post(app.id, body, "application/json", secret, delivery="d-2")
    again = _post(app.id, body, "application/json", secret, delivery="d-2")

    assert again.data["status"] == "duplicate"
    mock_enqueue.assert_called_once()


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
@pytest.mark.parametrize("payload", [
    {"ref": "refs/heads/main", "after": "0" * 40},
    {"ref": "refs/heads/main", "after": "f" * 40, "deleted": True},
])
def test_branch_deletion_push_is_ignored_and_changes_nothing(mock_enqueue, app_row, payload):
    app, secret = app_row
    resp = _post(app.id, json.dumps(payload), "application/json", secret)

    assert resp.status_code == 200
    assert resp.data["status"] == "ignored"
    mock_enqueue.assert_not_called()
    app.refresh_from_db()
    assert app.project_commit_hash == "c"


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_signed_deliveries_record_last_webhook_state(mock_enqueue, app_row):
    app, secret = app_row
    _post(app.id, json.dumps({"ref": "refs/heads/main", "after": "b" * 40}), "application/json", secret)
    app.refresh_from_db()
    assert app.last_webhook_result == "deployed"
    assert app.last_webhook_at is not None

    _post(app.id, json.dumps({"ref": "refs/heads/other"}), "application/json", secret)
    app.refresh_from_db()
    assert app.last_webhook_result == "ignored"

    _post(app.id, "{}", "application/json", secret, event="ping")
    app.refresh_from_db()
    assert app.last_webhook_result == "ping"


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment", side_effect=RuntimeError("down"))
def test_enqueue_failure_is_recorded_as_error(mock_enqueue, app_row):
    app, secret = app_row
    _post(app.id, json.dumps({"ref": "refs/heads/main"}), "application/json", secret)
    app.refresh_from_db()
    assert app.last_webhook_result == "error"


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_forged_delivery_does_not_touch_last_webhook_state(mock_enqueue, app_row):
    app, secret = app_row
    _post(app.id, json.dumps({"ref": "refs/heads/main"}), "application/json", secret, good_sig=False)
    app.refresh_from_db()
    assert app.last_webhook_at is None
    assert app.last_webhook_result is None


@pytest.mark.django_db
@patch("api.views.application.DeploymentQueue.enqueue_deployment")
def test_unknown_app_and_unconfigured_app_look_like_a_bad_signature(mock_enqueue, app_row):
    app, secret = app_row
    body = json.dumps({"ref": "refs/heads/main"})
    forged = _post(app.id, body, "application/json", secret, good_sig=False)
    unknown = _post(uuid.uuid4(), body, "application/json", secret)
    app.github_webhook_secret = None
    app.save(update_fields=["github_webhook_secret"])
    unconfigured = _post(app.id, body, "application/json", secret)
    assert (forged.status_code, forged.data) == (401, {"error": "Invalid signature"})
    assert (unknown.status_code, unknown.data) == (forged.status_code, forged.data)
    assert (unconfigured.status_code, unconfigured.data) == (forged.status_code, forged.data)
    mock_enqueue.assert_not_called()
