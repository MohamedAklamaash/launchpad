"""The internal list infrastructure-service reconciles its Application mirror against."""
import uuid

import pytest
from rest_framework.test import APIRequestFactory


@pytest.fixture
def owner(schema_db):
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"o-{uuid.uuid4()}@e.io", user_name="owner")


def _infra(owner):
    from api.models.infrastructure import Infrastructure

    return Infrastructure.objects.create(
        user=owner, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", code="123456789012",
    )


def _app(owner, infra, name):
    from api.models.application import Application

    return Application.objects.create(
        user=owner, infrastructure=infra, name=name, project_remote_url="https://github.com/acme/app",
        project_branch="main", project_commit_hash="abc", alloted_cpu=256, alloted_memory=512,
    )


def _get(query=""):
    from api.views.applications_internal import applications_for_mirror

    return applications_for_mirror(APIRequestFactory().get(f"/api/v1/internal/applications/mirror/{query}"))


@pytest.mark.django_db
def test_lists_the_mirror_fields_of_one_infrastructure(owner):
    infra, other = _infra(owner), _infra(owner)
    app = _app(owner, infra, "web")
    _app(owner, other, "elsewhere")

    response = _get(f"?infrastructure_id={infra.id}")

    assert response.status_code == 200
    assert response.data == {"count": 1, "applications": [{
        "id": str(app.id), "infrastructure_id": str(infra.id), "name": "web", "user_id": str(owner.id),
        "alloted_cpu": 256.0, "alloted_memory": 512.0, "last_deployed_at": None,
        "machine_size": "", "status": "CREATED", "is_sleeping": False, "kind": "web",
    }]}


@pytest.mark.django_db
def test_a_cron_app_carries_its_runs_per_day_and_timeout(owner):
    infra = _infra(owner)
    app = _app(owner, infra, "nightly")
    app.kind = "cron"
    app.job_config = {"schedule": "*/15 * * * *", "timeout_seconds": 600}
    app.save()

    row = _get(f"?infrastructure_id={infra.id}").data["applications"][0]

    assert row["runs_per_day"] == 96 and row["timeout_seconds"] == 600 and "job_config" not in row


@pytest.mark.django_db
def test_lists_several_infrastructures_at_once(owner):
    first, second, third = _infra(owner), _infra(owner), _infra(owner)
    _app(owner, first, "a")
    _app(owner, second, "b")
    _app(owner, third, "c")

    response = _get(f"?infrastructure_ids={first.id},{second.id}")

    assert sorted(a["name"] for a in response.data["applications"]) == ["a", "b"]
    assert _get(f"?infrastructure_ids={first.id},nope").status_code == 400


@pytest.mark.django_db
def test_lists_every_application_without_a_filter(owner):
    _app(owner, _infra(owner), "a")
    _app(owner, _infra(owner), "b")
    assert _get().data["count"] == 2


@pytest.mark.django_db
def test_rejects_a_malformed_infrastructure_id():
    assert _get("?infrastructure_id=nope").status_code == 400


def test_needs_the_internal_token_but_no_user_jwt(settings):
    from pathlib import Path

    from django.test import RequestFactory
    from shared.middleware.authentication import EXEMPT_EXACT_PATHS
    from shared.middleware.internal_auth import InternalAuthMiddleware

    path = "/api/v1/internal/applications/mirror/"
    assert path in EXEMPT_EXACT_PATHS, "service-to-service: no user JWT"
    production = (Path(__file__).resolve().parents[2] / "core" / "settings.py").read_text()
    exemptions = production[production.index("INTERNAL_AUTH_EXEMPT_PATHS"):production.index("INTERNAL_AUTH_HEADER_NAME")]
    assert "/internal" not in exemptions, "the internal token must stay required"
    settings.INTERNAL_AUTH_TOKEN = "tok"
    middleware = InternalAuthMiddleware(lambda request: "passed")

    assert middleware(RequestFactory().get(path)).status_code == 401
    assert middleware(RequestFactory().get(path, HTTP_X_INTERNAL_TOKEN="tok")) == "passed"
