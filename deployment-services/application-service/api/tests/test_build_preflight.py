"""The source preflight: what a repository is is decided from its files before a build is
spent. A Node front-end with no server builds and is served by nginx; a project that cannot run
is refused at deploy time with the exact fix; a Dockerfile build with no Dockerfile never
reaches CodeBuild. Driven through the CodeBuild start, the same path a deploy takes."""
import json
import uuid
from types import SimpleNamespace

import aws.codebuild_builder as cb_mod
import pytest
from aws.codebuild_buildpacks import PACK_BUILD_COMMAND

from api.builds.port import BuildError, BuildRequest
from api.tests.test_buildpacks import DESTINATION, _builder, _start


@pytest.fixture(autouse=True)
def buildpacks_on(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")


def _package(scripts=None, deps=None, dev=None):
    data = {"name": "site", "scripts": scripts or {}, "dependencies": deps or {}, "devDependencies": dev or {}}
    return json.dumps(data)


def _pack_env(kwargs) -> dict:
    overrides = {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}
    return dict(pair.split("=", 1) for pair in overrides["LP_BP_ENV"].split())


def _order(kwargs) -> list[str]:
    overrides = {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}
    return overrides["LP_BP_ORDER"].split()


def _refusal(files, monkeypatch) -> tuple[str, object]:
    session = _builder(monkeypatch, files)
    request = BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="r", image_tag="t", destination=DESTINATION,
        build_context="", dockerfile_path="Dockerfile", build_strategy="auto",
    )
    infra = SimpleNamespace(id=uuid.uuid4(), code="123456789012", is_mock=False)
    env = SimpleNamespace(build_project="proj", build_source_bucket="bucket", build_log_group="g")
    with pytest.raises(BuildError) as raised:
        cb_mod.CodeBuildBuilder().start(SimpleNamespace(id=uuid.uuid4(), name="my-app"), infra, env, request)
    session.clients["s3"].upload_file.assert_not_called()
    session.clients["codebuild"].start_build.assert_not_called()
    return str(raised.value), session


VITE = {"package.json": _package({"dev": "vite", "build": "vite build"}, dev={"vite": "5.4.11"}), "index.html": ""}
CRA = {
    "package.json": _package({"start": "react-scripts start", "build": "react-scripts build"},
                             deps={"react": "18", "react-scripts": "5.0.1"}),
    "public/index.html": "",
}
NEXT_EXPORT = {
    "package.json": _package({"build": "next build", "start": "next start"}, deps={"next": "14"}),
    "next.config.mjs": "export default { output: 'export' };",
}
ASTRO = {"package.json": _package({"build": "astro build", "dev": "astro dev"}, dev={"astro": "4"})}


@pytest.mark.parametrize("files,output_dir,single_page", [
    (VITE, "dist", True),
    (CRA, "build", True),
    (NEXT_EXPORT, "out", False),
    (ASTRO, "dist", False),
], ids=["vite", "cra", "next-export", "astro"])
def test_a_node_front_end_builds_and_is_served_by_nginx(monkeypatch, files, output_dir, single_page):
    kwargs, handle = _start(files, monkeypatch)
    env = _pack_env(kwargs)
    assert handle.state["method"] == "buildpacks"
    assert env["BP_NODE_RUN_SCRIPTS"] == "build"
    assert env["BP_WEB_SERVER"] == "nginx"
    assert _order(kwargs) == ["paketo-buildpacks/environment-variables", "paketo-buildpacks/web-servers"]
    assert env["BP_WEB_SERVER_ROOT"] == output_dir
    assert ("BP_WEB_SERVER_ENABLE_PUSH_STATE" in env) is single_page
    overrides = {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}
    assert overrides["LP_DETECTED"].startswith("Static site")


def test_an_express_app_with_a_start_script_is_a_node_server(monkeypatch):
    files = {"package.json": _package({"start": "node src/app.js"}, deps={"express": "4"}), "src/app.js": ""}
    kwargs, _ = _start(files, monkeypatch)
    assert _pack_env(kwargs) == {} and _order(kwargs) == []
    assert {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}["LP_DETECTED"] == "Node.js"


def test_an_express_app_with_only_an_index_file_is_a_node_server(monkeypatch):
    kwargs, _ = _start({"package.json": _package(deps={"express": "4"}), "index.js": ""}, monkeypatch)
    assert _pack_env(kwargs) == {}


def test_a_front_end_that_also_has_a_server_file_keeps_its_server(monkeypatch):
    files = {**VITE, "server.js": ""}
    kwargs, _ = _start(files, monkeypatch)
    assert _pack_env(kwargs) == {}


def test_a_plain_html_site_is_served_by_nginx(monkeypatch):
    kwargs, handle = _start({"index.html": "<p>hi</p>", "style.css": ""}, monkeypatch)
    assert handle.state["method"] == "buildpacks"
    assert _pack_env(kwargs) == {"BP_WEB_SERVER": "nginx", "BP_WEB_SERVER_ROOT": "."}
    assert _order(kwargs)


def test_a_node_api_with_no_entry_is_refused_with_the_fix_before_anything_is_uploaded(monkeypatch):
    message, _ = _refusal({"package.json": _package(deps={"express": "4"}), "src/api.js": ""}, monkeypatch)
    assert "no start script" in message and 'Add a "start" script' in message and "Dockerfile" in message


def test_a_build_script_without_a_known_framework_is_refused(monkeypatch):
    message, _ = _refusal({"package.json": _package({"build": "tsc"}, dev={"typescript": "5"})}, monkeypatch)
    assert 'Add a "start" script' in message


def test_an_unreadable_package_json_is_refused(monkeypatch):
    message, _ = _refusal({"package.json": "{not json"}, monkeypatch)
    assert 'Add a "start" script' in message


def test_angular_is_refused_because_its_output_folder_is_not_known(monkeypatch):
    files = {"package.json": _package({"build": "ng build"}, dev={"@angular/cli": "17"})}
    message, _ = _refusal(files, monkeypatch)
    assert "Angular" in message and "Dockerfile" in message


def test_next_without_export_and_without_a_server_script_is_refused(monkeypatch):
    files = {"package.json": _package({"build": "next build", "dev": "next dev"}, deps={"next": "14"})}
    message, _ = _refusal(files, monkeypatch)
    assert 'Add a "start" script' in message


def test_other_languages_build_as_before(monkeypatch):
    kwargs, handle = _start(["requirements.txt", "Procfile"], monkeypatch)
    assert handle.state["method"] == "buildpacks" and _pack_env(kwargs) == {}


def test_the_dockerfile_strategy_refuses_a_missing_dockerfile_before_a_build_starts(monkeypatch):
    session = _builder(monkeypatch, {"index.html": ""})
    request = BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="r", image_tag="t", destination=DESTINATION,
        build_context="", dockerfile_path="docker/Dockerfile", build_strategy="dockerfile",
    )
    infra = SimpleNamespace(id=uuid.uuid4(), code="123456789012", is_mock=False)
    env = SimpleNamespace(build_project="proj", build_source_bucket="bucket", build_log_group="g")
    with pytest.raises(BuildError) as raised:
        cb_mod.CodeBuildBuilder().start(SimpleNamespace(id=uuid.uuid4(), name="my-app"), infra, env, request)
    assert "No Dockerfile was found at docker/Dockerfile" in str(raised.value)
    session.clients["codebuild"].start_build.assert_not_called()


def test_with_the_flag_off_a_missing_dockerfile_is_still_refused_early(monkeypatch):
    monkeypatch.delenv("BUILDPACKS_ENABLED")
    session = _builder(monkeypatch, {"index.html": ""})
    request = BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="r", image_tag="t", destination=DESTINATION,
        build_context="", dockerfile_path="Dockerfile", build_strategy="auto",
    )
    infra = SimpleNamespace(id=uuid.uuid4(), code="123456789012", is_mock=False)
    env = SimpleNamespace(build_project="proj", build_source_bucket="bucket", build_log_group="g")
    with pytest.raises(BuildError, match="No Dockerfile was found"):
        cb_mod.CodeBuildBuilder().start(SimpleNamespace(id=uuid.uuid4(), name="my-app"), infra, env, request)
    session.clients["codebuild"].start_build.assert_not_called()


def test_the_pack_command_passes_only_preflight_settings_through_one_array():
    assert PACK_BUILD_COMMAND.endswith('${bp_env[@]+"${bp_env[@]}"}')
