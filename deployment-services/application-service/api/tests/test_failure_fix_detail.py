"""The application detail response always explains a failure with steps, and never shows a bare raw error."""
import pytest

from api.tests.test_failure_hint_detail import _req, make_app  # noqa: F401


@pytest.mark.django_db
def test_known_failure_returns_numbered_steps_and_a_snippet(make_app):  # noqa: F811
    from api.views.application import ApplicationDetailDeleteView

    app, user = make_app("FAILED", "Build failed in BUILD: COMMAND_EXECUTION_ERROR\nfailed to read dockerfile: no such file")
    hint = ApplicationDetailDeleteView().get(_req(user.id), pk=str(app.id)).data["failure_hint"]

    assert hint["code"] == "dockerfile_missing"
    assert len(hint["steps"]) >= 2
    assert "nginx" in hint["snippet"]["code"]


@pytest.mark.django_db
def test_unknown_failure_never_shows_a_bare_raw_error(make_app):  # noqa: F811
    from api.views.application import ApplicationDetailDeleteView

    app, user = make_app("FAILED", "Deployment failed: the gizmo exploded with error 42")
    hint = ApplicationDetailDeleteView().get(_req(user.id), pk=str(app.id)).data["failure_hint"]

    assert hint["code"] == "unmatched_failure"
    assert "gizmo exploded" in hint["reason"]
    assert len(hint["steps"]) == 3
    assert hint["deployment_id"] == str(app.id)


@pytest.mark.django_db
def test_failed_webhook_delivery_carries_its_fix(make_app):  # noqa: F811
    from api.views.application import ApplicationDetailDeleteView

    app, user = make_app("ACTIVE", None)
    app.last_webhook_result = "error"
    app.save(update_fields=["last_webhook_result"])
    data = ApplicationDetailDeleteView().get(_req(user.id), pk=str(app.id)).data

    assert data["webhook_hint"]["code"] == "webhook_delivery_error"
