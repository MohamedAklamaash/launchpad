"""The install, build and start commands through the create, update and detail endpoints: what is stored,
what is refused and why, and that previews copy them."""
import pytest

from api.tests.org_authz_support import (
    add_member,
    call_class_view,
    make_org,
    make_stack,
    token_user,
)


@pytest.fixture(autouse=True)
def buildpacks_on(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")


@pytest.fixture
def org(orgs_on, schema_db):
    return make_org()


def _owner(org):
    return token_user(org=org, account_id=add_member(org, "owner"))


def _create(factory, org, **overrides):
    from api.views.application import ApplicationListCreateView

    infra, _ = make_stack(organization=org)
    body = {"name": "fresh", "project_remote_url": "https://github.com/o/r", "project_branch": "main",
            "alloted_cpu": 0.25, "alloted_memory": 0.5, "infrastructure_id": str(infra.id), **overrides}
    return call_class_view(factory, ApplicationListCreateView, _owner(org), "post", data=body)


def _patch(factory, org, app, data):
    from api.views.application import ApplicationUpdateView

    return call_class_view(factory, ApplicationUpdateView, _owner(org), "patch", data=data, pk=app.id)


def _detail(factory, org, app):
    from api.views.application import ApplicationDetailDeleteView

    return call_class_view(factory, ApplicationDetailDeleteView, _owner(org), "get", pk=app.id).data


@pytest.mark.django_db
def test_a_web_app_stores_trimmed_commands_and_the_detail_shows_them(factory, org):
    from api.models.application import Application

    resp = _create(factory, org, install_command=" npm ci ", build_command="npm run build", start_command=" node server.js ")
    assert resp.status_code == 201, resp.data
    app = Application.objects.get(name="fresh")
    assert (app.install_command, app.build_command, app.start_command) == ("npm ci", "npm run build", "node server.js")
    detail = _detail(factory, org, app)
    assert (detail["install_command"], detail["build_command"], detail["start_command"]) == ("npm ci", "npm run build", "node server.js")


@pytest.mark.django_db
def test_an_app_without_commands_shows_empty_strings_and_stores_none(factory, org):
    from api.models.application import Application

    assert _create(factory, org).status_code == 201
    app = Application.objects.get(name="fresh")
    assert (app.install_command, app.build_command, app.start_command) == (None, None, None)
    detail = _detail(factory, org, app)
    assert (detail["install_command"], detail["build_command"], detail["start_command"]) == ("", "", "")


@pytest.mark.django_db
def test_update_sets_changes_and_clears_each_command(factory, org):
    _create(factory, org)
    from api.models.application import Application

    app = Application.objects.get(name="fresh")
    resp = _patch(factory, org, app, {"start_command": "gunicorn app:app", "build_command": "npm run build"})
    assert resp.status_code == 200 and resp.data["start_command"] == "gunicorn app:app"
    app.refresh_from_db()
    assert (app.start_command, app.build_command, app.install_command) == ("gunicorn app:app", "npm run build", None)
    assert _patch(factory, org, app, {"start_command": "", "build_command": None}).status_code == 200
    app.refresh_from_db()
    assert (app.start_command, app.build_command) == (None, None)


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["install_command", "build_command", "start_command"])
@pytest.mark.parametrize("value,message", [
    ("x" * 256, "Keep it under 255 characters"),
    ("npm ci\nrm -rf /", "Use a single line"),
    ("npm\tci", "Use a single line"),
    ("node \"unclosed.js", "The quotes do not match"),
])
def test_a_command_over_the_limit_with_a_newline_or_with_unbalanced_quotes_is_refused_plainly(factory, org, field, value, message):
    from api.models.application import Application

    refused = _create(factory, org, **{field: value})
    assert refused.status_code == 400 and message in refused.data["error"]
    assert not Application.objects.filter(name="fresh").exists()
    _create(factory, org)
    app = Application.objects.get(name="fresh")
    refused = _patch(factory, org, app, {field: value})
    assert refused.status_code == 400 and message in refused.data["error"]


@pytest.mark.django_db
def test_exactly_255_characters_are_accepted(factory, org):
    assert _create(factory, org, start_command="a" * 255).status_code == 201


@pytest.mark.django_db
def test_install_and_build_commands_are_refused_for_a_dockerfile_build(factory, org):
    refused = _create(factory, org, build_strategy="dockerfile", install_command="npm ci")
    assert refused.status_code == 400 and "only apply to builds without a Dockerfile" in refused.data["error"]
    assert _create(factory, org, build_strategy="dockerfile", start_command="node server.js").status_code == 201


@pytest.mark.django_db
def test_switching_to_a_dockerfile_build_while_install_is_set_is_refused(factory, org):
    from api.models.application import Application

    _create(factory, org, install_command="npm ci")
    app = Application.objects.get(name="fresh")
    refused = _patch(factory, org, app, {"build_strategy": "dockerfile"})
    assert refused.status_code == 400 and "Clear them" in refused.data["error"]
    assert _patch(factory, org, app, {"build_strategy": "dockerfile", "install_command": ""}).status_code == 200


@pytest.mark.django_db
def test_install_and_build_commands_are_refused_while_buildpacks_are_off(factory, org, monkeypatch):
    monkeypatch.delenv("BUILDPACKS_ENABLED")
    refused = _create(factory, org, build_command="npm run build")
    assert refused.status_code == 400 and "not enabled on this Launchpad" in refused.data["error"]
    assert _create(factory, org, start_command="node server.js").status_code == 201


@pytest.mark.django_db
def test_an_unrelated_update_is_not_blocked_by_commands_stored_before_buildpacks_were_turned_off(factory, org, monkeypatch):
    from api.models.application import Application

    _create(factory, org, install_command="npm ci")
    monkeypatch.delenv("BUILDPACKS_ENABLED")
    app = Application.objects.get(name="fresh")
    assert _patch(factory, org, app, {"description": "still editable"}).status_code == 200


@pytest.mark.django_db
def test_a_preview_copies_the_commands_from_its_parent():
    from api.services.pr_preview_service import BUILD_SETTINGS

    assert {"install_command", "build_command", "start_command"} <= set(BUILD_SETTINGS)
