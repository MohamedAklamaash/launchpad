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
    files = {**VITE, "server.js": "require('express')().listen(8080)"}
    kwargs, _ = _start(files, monkeypatch)
    assert _pack_env(kwargs) == {}


def test_a_bundler_entry_file_at_the_root_does_not_make_a_front_end_a_server(monkeypatch):
    kwargs, _ = _start({**VITE, "main.js": "import './style.css'", "index.js": ""}, monkeypatch)
    assert _pack_env(kwargs)["BP_WEB_SERVER"] == "nginx"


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


def test_next_without_export_and_without_a_start_script_is_refused_with_the_scripts_to_add(monkeypatch):
    files = {"package.json": _package({"build": "next build", "dev": "next dev"}, deps={"next": "14"})}
    message, _ = _refusal(files, monkeypatch)
    assert '"start": "next start"' in message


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


def _procfile(kwargs) -> str:
    return {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}["LP_PROCFILE"]


def test_a_vite_outdir_is_the_folder_nginx_serves(monkeypatch):
    files = {**VITE, "vite.config.ts": "export default defineConfig({ build: { outDir: './public_html' } })"}
    kwargs, _ = _start(files, monkeypatch)
    assert _pack_env(kwargs)["BP_WEB_SERVER_ROOT"] == "public_html"


def test_a_vite_outdir_that_is_computed_is_refused_instead_of_serving_an_empty_site(monkeypatch):
    files = {**VITE, "vite.config.ts": "export default { build: { outDir: path.resolve(__dirname, 'x') } }"}
    message, _ = _refusal(files, monkeypatch)
    assert "outDir" in message and "Dockerfile" in message


def test_a_cra_build_path_is_the_folder_nginx_serves(monkeypatch):
    kwargs, _ = _start({**CRA, ".env": "BUILD_PATH=./web-build\n"}, monkeypatch)
    assert _pack_env(kwargs)["BP_WEB_SERVER_ROOT"] == "web-build"


def test_an_absolute_output_folder_is_refused(monkeypatch):
    message, _ = _refusal({**CRA, ".env": "BUILD_PATH=/var/www"}, monkeypatch)
    assert "BUILD_PATH" in message


def test_next_with_build_and_start_scripts_builds_before_it_starts(monkeypatch):
    files = {"package.json": _package({"build": "next build", "start": "next start"}, deps={"next": "14"})}
    kwargs, _ = _start(files, monkeypatch)
    assert _pack_env(kwargs) == {"BP_NODE_RUN_SCRIPTS": "build", "NODE_ENV": "production"} and _order(kwargs) == []


@pytest.mark.parametrize("requirements,source,expected", [
    ("flask\ngunicorn\n", {"app.py": "from flask import Flask\napp = Flask(__name__)\n"},
     "gunicorn app:app --bind 0.0.0.0:$PORT"),
    ("flask\ngunicorn\n", {"wsgi.py": "application = Flask(__name__)\n"},
     "gunicorn wsgi:application --bind 0.0.0.0:$PORT"),
    ("flask\ngunicorn\n", {"app.py": "def create_app():\n    return 1\n"},
     'gunicorn "app:create_app()" --bind 0.0.0.0:$PORT'),
    ("fastapi[standard]\nuvicorn\n", {"main.py": "app = FastAPI()\n"},
     "uvicorn main:app --host 0.0.0.0 --port $PORT"),
    ("fastapi\nuvicorn\n", {"app/main.py": "api = FastAPI(title='x')\n"},
     "uvicorn app.main:api --host 0.0.0.0 --port $PORT"),
    ("django\ngunicorn\n", {"manage.py": "", "shop/wsgi.py": ""}, "gunicorn shop.wsgi --bind 0.0.0.0:$PORT"),
])
def test_python_without_a_procfile_gets_one_from_the_framework_it_uses(monkeypatch, requirements, source, expected):
    kwargs, handle = _start({"requirements.txt": requirements, **source}, monkeypatch)
    assert handle.state["method"] == "buildpacks" and _procfile(kwargs) == expected


def test_a_repository_procfile_is_never_replaced(monkeypatch):
    kwargs, _ = _start({"requirements.txt": "flask\ngunicorn\n", "Procfile": "web: x", "app.py": "app = Flask(1)"},
                       monkeypatch)
    assert _procfile(kwargs) == ""


def test_flask_without_gunicorn_is_refused_with_the_line_to_add(monkeypatch):
    message, _ = _refusal({"requirements.txt": "flask\n", "app.py": "app = Flask(1)"}, monkeypatch)
    assert "Add gunicorn to requirements.txt" in message


def test_python_with_no_way_to_start_it_is_refused_with_a_procfile_example(monkeypatch):
    message, _ = _refusal({"requirements.txt": "requests\n", "script.py": ""}, monkeypatch)
    assert "web: gunicorn" in message


@pytest.mark.parametrize("files", [{"pyproject.toml": "[tool.poetry]"}, {"Pipfile": ""}])
def test_poetry_and_pipenv_projects_are_refused_with_the_requirements_fix(monkeypatch, files):
    message, _ = _refusal(files, monkeypatch)
    assert "requirements.txt" in message and "Dockerfile" in message


def test_php_is_refused_because_the_builder_has_no_php(monkeypatch):
    message, _ = _refusal({"composer.json": "{}", "index.php": ""}, monkeypatch)
    assert "PHP" in message and "Dockerfile" in message


@pytest.mark.parametrize("engines", ["14.x", ">=14 <16", "^16.0.0", "18"])
def test_a_node_version_the_builder_lacks_is_refused_with_the_versions_it_has(monkeypatch, engines):
    files = {"package.json": json.dumps({"engines": {"node": engines}, "scripts": {"start": "node a.js"}})}
    message, _ = _refusal(files, monkeypatch)
    assert "does not have" in message and "20, 22, 24, 26" in message


@pytest.mark.parametrize("engines", [">=18", "20.x", "^22.0.0", "20 || 22", "~24.23", "lts/*"])
def test_a_node_version_the_builder_has_builds(monkeypatch, engines):
    files = {"package.json": json.dumps({"engines": {"node": engines}, "scripts": {"start": "node a.js"}})}
    _, handle = _start(files, monkeypatch)
    assert handle.state["method"] == "buildpacks"


def test_nvmrc_and_python_version_pins_are_checked_too(monkeypatch):
    message, _ = _refusal({"package.json": _package({"start": "x"}), ".nvmrc": "v12.22.0"}, monkeypatch)
    assert "Node.js v12.22.0" in message
    message, _ = _refusal({"requirements.txt": "x", "Procfile": "w", "runtime.txt": "python-3.8.10"}, monkeypatch)
    assert "Python 3.8.10" in message and "3.10, 3.11" in message


def test_a_project_in_a_subfolder_is_refused_at_build_time_with_the_context_to_set(monkeypatch):
    message, _ = _refusal({"README.md": "", "web/package.json": VITE["package.json"], "web/index.html": ""}, monkeypatch)
    assert "Set the build context to web" in message


def test_the_build_context_is_what_the_build_reads_in_a_monorepo(monkeypatch):
    files = {"README.md": "", "web/package.json": VITE["package.json"], "web/index.html": ""}
    kwargs, _ = _start(files, monkeypatch, build_context="web")
    assert _pack_env(kwargs)["BP_WEB_SERVER_ROOT"] == "dist"
    overrides = {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}
    assert overrides["LP_CONTEXT_DIR"].endswith("/web")


def test_the_pack_command_passes_only_preflight_settings_through_one_array():
    assert PACK_BUILD_COMMAND.endswith('${bp_env[@]+"${bp_env[@]}"}')
