"""The application detail response carries a plain-language failure_hint next to
error_message for known AWS/build/deploy failures, and none when the app is healthy."""
import uuid
from types import SimpleNamespace

import pytest


def _req(user_id):
    return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.fixture
def make_app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(status, error_message):
        user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
        infra = Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
            max_cpu=1024, max_memory=2048, is_mock=True, code="123456789012", is_cloud_authenticated=True,
        )
        app = Application.objects.create(
            user=user, infrastructure=infra, name="hint-app",
            project_remote_url="https://github.com/o/r", project_branch="main",
            project_commit_hash="a" * 40, port=8080, alloted_cpu=256, alloted_memory=512,
            status=status, error_message=error_message,
        )
        return app, user
    return _make


@pytest.mark.django_db
def test_failed_deploy_gets_a_hint(make_app):
    from api.views.application import ApplicationDetailDeleteView

    app, user = make_app("FAILED", "Deployment failed: ECS deployment circuit breaker triggered. Check CloudWatch logs")
    response = ApplicationDetailDeleteView().get(_req(user.id), pk=str(app.id))

    assert response.status_code == 200
    assert response.data["failure_hint"]["code"] == "app_unhealthy"
    assert "8080" in response.data["failure_hint"]["next_step"]


@pytest.mark.django_db
def test_active_app_has_no_error_and_no_hint(make_app):
    from api.views.application import ApplicationDetailDeleteView

    app, user = make_app("ACTIVE", "old error from a previous attempt: circuit breaker")
    response = ApplicationDetailDeleteView().get(_req(user.id), pk=str(app.id))

    assert response.data["error_message"] is None
    assert response.data["failure_hint"] is None
