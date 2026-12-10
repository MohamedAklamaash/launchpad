"""Application create/update run their payload through the serializers, a caller outside the
app's org cannot tell "exists elsewhere" from "does not exist", and retry is only for
failed deployments."""
import uuid

import pytest

from api.tests.org_authz_support import (
    add_member,
    call_class_view,
    make_org,
    make_stack,
    token_user,
)

pytestmark = pytest.mark.django_db

CREATE_BODY = {
    "name": "fresh", "project_remote_url": "https://github.com/o/r", "project_branch": "main",
    "alloted_cpu": 0.25, "alloted_memory": 0.5,
}


@pytest.fixture
def org(orgs_on, schema_db):
    return make_org()


def _owner(org):
    return token_user(org=org, account_id=add_member(org, "owner"))


def _create(factory, org, **overrides):
    from api.views.application import ApplicationListCreateView

    infra, _ = make_stack(organization=org)
    body = {**CREATE_BODY, "infrastructure_id": str(infra.id), **overrides}
    return call_class_view(factory, ApplicationListCreateView, _owner(org), "post", data=body)


def _patch(factory, org, app, data):
    from api.views.application import ApplicationUpdateView

    return call_class_view(factory, ApplicationUpdateView, _owner(org), "patch", data=data, pk=app.id)


@pytest.mark.parametrize("envs,fragment", [
    ({"PORT": "80"}, "reserved"),
    ({"AWS_SESSION_TOKEN": "x"}, "reserved"),
    ({"1BAD": "x"}, "Invalid environment variable name"),
    ({"has-dash": "x"}, "Invalid environment variable name"),
    (["A=1"], "must be a dictionary"),
    ("A=1", "must be a dictionary"),
])
def test_create_rejects_bad_envs(factory, org, envs, fragment):
    resp = _create(factory, org, envs=envs)
    assert resp.status_code == 400
    assert fragment in resp.data["error"]


def test_create_rejects_a_non_github_repository(factory, org):
    resp = _create(factory, org, project_remote_url="https://gitlab.com/o/r")
    assert resp.status_code == 400
    assert "GitHub" in resp.data["error"]


def test_create_accepts_a_legitimate_payload(factory, org):
    resp = _create(factory, org, envs={"API_KEY": "v", "_x1": "y"}, description="d", port=8080)
    assert resp.status_code == 201, resp.data


@pytest.mark.parametrize("envs,fragment", [
    ({"PORT": "80"}, "reserved"),
    ({"AWS_ACCESS_KEY_ID": "x"}, "reserved"),
    ({"bad key": "x"}, "Invalid environment variable name"),
    (["A=1"], "must be a dictionary"),
])
def test_update_rejects_bad_envs(factory, org, envs, fragment):
    _, app = make_stack(organization=org)
    resp = _patch(factory, org, app, {"envs": envs})
    assert resp.status_code == 400
    assert fragment in resp.data["error"]


def test_update_accepts_the_payload_the_edit_sheet_sends(factory, org):
    _, app = make_stack(organization=org)
    resp = _patch(factory, org, app, {
        "name": "renamed", "description": "", "project_branch": "main", "dockerfile_path": "Dockerfile",
        "port": 8081, "alloted_cpu": 0.25, "alloted_memory": 0.5, "envs": {"K": "v"},
        "attached_database_ids": [],
    })
    assert resp.status_code == 200, resp.data


def test_foreign_patch_and_delete_are_404_like_a_missing_app(factory, org):
    from api.views.application import ApplicationDetailDeleteView, ApplicationUpdateView

    _, foreign = make_stack(organization=make_org())
    missing = uuid.uuid4()
    user = _owner(org)

    for pk in (foreign.id, missing):
        patched = call_class_view(factory, ApplicationUpdateView, user, "patch", data={"description": "d"}, pk=pk)
        deleted = call_class_view(factory, ApplicationDetailDeleteView, user, "delete", pk=pk)
        assert (patched.status_code, patched.data) == (404, {"error": "Application not found"})
        assert (deleted.status_code, deleted.data) == (404, {"error": "Application not found"})


def test_deployments_and_resume_give_identical_bodies_for_foreign_and_missing(factory, org):
    from api.views.application import (
        ApplicationDeploymentsView,
        ApplicationResumeAutoDeployView,
    )

    _, foreign = make_stack(organization=make_org())
    user = _owner(org)

    for view_class, method in ((ApplicationDeploymentsView, "get"), (ApplicationResumeAutoDeployView, "post")):
        responses = [
            call_class_view(factory, view_class, user, method, pk=pk) for pk in (foreign.id, uuid.uuid4())
        ]
        assert [r.status_code for r in responses] == [404, 404]
        assert responses[0].data == responses[1].data == {"error": "Application not found"}


def test_retry_is_refused_unless_the_application_failed(factory, org):
    from api.views.application import ApplicationRetryDeployView

    _, app = make_stack(organization=org, status="ACTIVE")
    resp = call_class_view(factory, ApplicationRetryDeployView, _owner(org), "post", pk=app.id)
    assert resp.status_code == 409
    app.refresh_from_db()
    assert app.status == "ACTIVE"
