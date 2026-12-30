"""Install, build and start commands, end to end: what the API accepts, what a buildpacks build does with
them (read from the CodeBuild start the way a deploy takes it), and how every runtime passes a Dockerfile
image's start command to the container without a shell Launchpad wrote."""
import io
import shlex
import subprocess
import tarfile
import uuid
from types import SimpleNamespace

import aws.codebuild_builder as cb_mod
import pytest
from aws.codebuild_buildpacks import PRINT_WARNINGS_COMMAND, WRITE_PROCFILE_COMMAND
from shared.errors.failure_hints import explain_failure

from api.build_commands import BuildCommands, runtime_command
from api.builds import registry
from api.builds.port import BuildError, BuildRequest
from api.runtimes.ec2 import container_script
from api.tests.test_background_jobs import (  # noqa: F401
    _k8s_objects,
    _named,
    calls,
    deploy,
    jobs_on,
    make_app,
)
from api.tests.test_buildpacks import ACCOUNT_ID, DESTINATION, TOP, _Session

REPO = "https://github.com/o/r"


@pytest.fixture
def buildpacks_on(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")


@pytest.fixture
def buildpacks_off(monkeypatch):
    monkeypatch.delenv("BUILDPACKS_ENABLED", raising=False)


def _tarball(files):
    """{name: text} or {name: (text, mode)}."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for name, content in files.items():
            text, mode = content if isinstance(content, tuple) else (content, 0o644)
            body = text.encode()
            info = tarfile.TarInfo(f"{TOP}/{name}")
            info.size, info.mode = len(body), mode
            tar.addfile(info, io.BytesIO(body))
    return data.getvalue()


def _build(files, monkeypatch, strategy="auto", install=None, build=None, start=None):
    session = _Session()
    monkeypatch.setattr(cb_mod, "create_boto3_session", lambda _i, config=None: session)

    def fetch(_app, _sha, dest):
        with open(dest, "wb") as f:
            f.write(_tarball(files))

    monkeypatch.setattr(cb_mod, "fetch_source_tarball", fetch)
    request = BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="r", image_tag="t", destination=DESTINATION,
        build_context="", dockerfile_path="Dockerfile", build_strategy=strategy,
        commands=BuildCommands(install, build, start),
    )
    infra = SimpleNamespace(id=uuid.uuid4(), code=ACCOUNT_ID, is_mock=False)
    env = SimpleNamespace(build_project="proj", build_source_bucket="bucket", build_log_group="g")
    cb_mod.CodeBuildBuilder().start(SimpleNamespace(id=uuid.uuid4(), name="my-app"), infra, env, request)
    return session


def _env(session) -> dict:
    kwargs = session.clients["codebuild"].start_build.call_args.kwargs
    return {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}


def _refused(files, monkeypatch, **commands) -> str:
    with pytest.raises(BuildError) as raised:
        _build(files, monkeypatch, **commands)
    return str(raised.value)


NODE_NO_START = '{"name":"api","dependencies":{"express":"4"},"scripts":{}}'
NODE_TS = '{"name":"api","scripts":{"compile":"tsc -p ."},"devDependencies":{"typescript":"5"}}'
CRA = (
    '{"name":"site","scripts":{"start":"react-scripts start","build":"react-scripts build"},'
    '"dependencies":{"react":"18","react-scripts":"5.0.1"}}'
)
PY_PLAIN = {"requirements.txt": "gunicorn\n", "app.py": "print('no framework object here')\n"}


@pytest.fixture(autouse=True)
def _flag(buildpacks_on):
    return None


# -- the start command on a buildpacks build ---------------------------------------------------

def test_a_node_repo_with_no_start_script_deploys_once_a_start_command_is_set(monkeypatch):
    files = {"package.json": NODE_NO_START, "src/api.js": ""}
    assert "Add a \"start\" script" in _refused(files, monkeypatch)
    session = _build(files, monkeypatch, start="node src/api.js")
    env = _env(session)
    assert env["LP_PROCFILE"] == "node src/api.js"
    assert env["LP_DETECTED"] == "Node.js" and env["LP_BP_ENV"] == ""


def test_a_python_repo_with_no_known_framework_deploys_with_a_gunicorn_override(monkeypatch):
    assert "Procfile" in _refused(PY_PLAIN, monkeypatch)
    env = _env(_build(PY_PLAIN, monkeypatch, start="gunicorn app:app --bind 0.0.0.0:$PORT"))
    assert env["LP_PROCFILE"] == "gunicorn app:app --bind 0.0.0.0:$PORT"
    assert env["LP_DETECTED"] == "Python"


def test_a_start_command_replaces_the_generated_framework_procfile(monkeypatch):
    files = {"requirements.txt": "flask\ngunicorn\n", "app.py": "app = Flask(__name__)\n"}
    assert _env(_build(files, monkeypatch))["LP_PROCFILE"] == "gunicorn app:app --bind 0.0.0.0:$PORT"
    env = _env(_build(files, monkeypatch, start="gunicorn -w 4 app:app"))
    assert env["LP_PROCFILE"] == "gunicorn -w 4 app:app"


def test_a_repository_procfile_and_a_start_command_together_are_refused_with_the_fix(monkeypatch):
    files = {**PY_PLAIN, "Procfile": "web: gunicorn app:app\n"}
    message = _refused(files, monkeypatch, start="python app.py")
    assert "Procfile" in message and "Clear the Start command" in message and "remove the Procfile" in message
    assert explain_failure(message, "aws", "build")["code"] == "buildpacks_procfile_and_start_command"
    assert _env(_build(files, monkeypatch))["LP_PROCFILE"] == ""


def test_a_static_front_end_with_a_start_command_becomes_a_server_that_builds_first(monkeypatch):
    files = {"package.json": CRA, "public/index.html": ""}
    assert _env(_build(files, monkeypatch))["LP_BP_ORDER"] != ""
    env = _env(_build(files, monkeypatch, start="npx serve -s build -l $PORT"))
    assert env["LP_PROCFILE"] == "npx serve -s build -l $PORT"
    assert env["LP_BP_ORDER"] == "" and env["LP_BP_ENV"] == "BP_NODE_RUN_SCRIPTS=build"


def test_a_plain_html_site_has_nothing_to_start(monkeypatch):
    message = _refused({"index.html": "<p>hi</p>"}, monkeypatch, start="node server.js")
    assert "plain HTML site" in message and "Clear the Start command" in message


def test_the_procfile_line_is_written_verbatim_whatever_the_command_contains(tmp_path):
    command = "node \"a b.js\" --flag='x y' && echo $PORT"
    done = subprocess.run(
        ["bash", "-c", WRITE_PROCFILE_COMMAND], cwd=tmp_path, env={"LP_PROCFILE": command, "PATH": "/usr/bin:/bin"},
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0 and done.stdout == ""
    assert (tmp_path / "Procfile").read_text() == f"web: {command}\n"
    assert [p.name for p in tmp_path.iterdir()] == ["Procfile"]


def test_no_procfile_is_written_without_a_start_command(tmp_path):
    subprocess.run(["bash", "-c", WRITE_PROCFILE_COMMAND], cwd=tmp_path, env={"PATH": "/usr/bin:/bin"}, check=True)
    assert list(tmp_path.iterdir()) == []


# -- a start script from the repository --------------------------------------------------------

def test_a_start_script_that_is_not_in_the_repository_is_refused(monkeypatch):
    message = _refused({"package.json": NODE_NO_START}, monkeypatch, start="./start.sh")
    assert "start.sh" in message and "no file" in message
    assert explain_failure(message, "aws", "build")["code"] == "buildpacks_start_script_missing"


def test_a_start_script_without_the_executable_bit_builds_with_a_warning_and_the_chmod_fix(monkeypatch):
    files = {"package.json": NODE_NO_START, "start.sh": ("node x.js\n", 0o644)}
    session = _build(files, monkeypatch, start="./start.sh")
    warning = _env(session)["LP_WARNINGS"]
    assert "start.sh is not marked executable" in warning and "--chmod=+x start.sh" in warning


def test_an_executable_start_script_or_a_shell_invocation_has_no_warning(monkeypatch):
    executable = {"package.json": NODE_NO_START, "start.sh": ("node x.js\n", 0o755)}
    assert "LP_WARNINGS" not in _env(_build(executable, monkeypatch, start="./start.sh"))
    plain = {"package.json": NODE_NO_START, "start.sh": ("node x.js\n", 0o644)}
    assert "LP_WARNINGS" not in _env(_build(plain, monkeypatch, start="sh start.sh"))


def test_the_warning_reaches_the_build_log():
    done = subprocess.run(
        ["bash", "-c", PRINT_WARNINGS_COMMAND], env={"LP_WARNINGS": "start.sh is not marked executable.", "PATH": "/usr/bin:/bin"},
        capture_output=True, text=True, check=True,
    )
    assert done.stdout == "[launchpad] warning: start.sh is not marked executable.\n"


# -- the build command and the install command ------------------------------------------------

def test_a_node_build_command_becomes_the_script_the_buildpack_runs(monkeypatch):
    files = {"package.json": NODE_TS, "dist/index.js": ""}
    env = _env(_build(files, monkeypatch, build="npm run compile", start="node dist/index.js"))
    assert env["LP_BP_ENV"] == "BP_NODE_RUN_SCRIPTS=compile" and env["LP_PROCFILE"] == "node dist/index.js"
    assert "BP_NODE_RUN_SCRIPTS=compile" in _env(_build(
        {"package.json": NODE_TS, "server.js": ""}, monkeypatch, build="yarn compile"))["LP_BP_ENV"]


def test_a_build_command_replaces_the_scripts_a_front_end_runs(monkeypatch):
    package = CRA.replace('"build":"react-scripts build"', '"build":"react-scripts build","bundle":"vite build"')
    env = _env(_build({"package.json": package, "public/index.html": ""}, monkeypatch, build="npm run bundle"))
    assert "BP_NODE_RUN_SCRIPTS=bundle" in env["LP_BP_ENV"] and "BP_WEB_SERVER=nginx" in env["LP_BP_ENV"]


@pytest.mark.parametrize("command,needle", [
    ("tsc -p . && node build.js", "as typed"),
    ("npm run missing", 'no script with that name (it has: compile)'),
    ("npm run compile -- --watch", "as typed"),
])
def test_a_build_command_that_is_not_a_package_script_is_refused_with_the_reason(monkeypatch, command, needle):
    message = _refused({"package.json": NODE_TS, "server.js": ""}, monkeypatch, build=command)
    assert needle in message
    assert explain_failure(message, "aws", "build")["code"] == "buildpacks_build_command_unsupported"


def test_the_install_command_must_be_the_one_the_node_buildpack_runs(monkeypatch):
    locked = {"package.json": NODE_TS, "package-lock.json": "{}", "server.js": ""}
    _build(locked, monkeypatch, install="npm ci")
    message = _refused(locked, monkeypatch, install="npm install")
    assert "package-lock.json" in message and "`npm ci`" in message
    assert explain_failure(message, "aws", "build")["code"] == "buildpacks_install_command_unsupported"
    _build({"package.json": NODE_TS, "yarn.lock": "", "server.js": ""}, monkeypatch, install="yarn install --frozen-lockfile")
    _build({"package.json": NODE_TS, "server.js": ""}, monkeypatch, install="npm install")


@pytest.mark.parametrize("files,label", [
    (PY_PLAIN, "Python"),
    ({"go.mod": "module x\n"}, "Go"),
])
@pytest.mark.parametrize("field", ["install", "build"])
def test_stacks_that_install_and_build_on_their_own_refuse_the_commands_instead_of_ignoring_them(
    monkeypatch, files, label, field,
):
    message = _refused({**files, "Procfile": ""} if label == "Python" else files, monkeypatch, **{field: "make"})
    assert f"{label} buildpack installs and builds on its own" in message and f"custom {field} command" in message
    assert explain_failure(message, "aws", "build")["code"].startswith("buildpacks_")


# -- a Dockerfile build ------------------------------------------------------------------------

def test_a_dockerfile_build_refuses_install_and_build_commands_and_ignores_nothing(monkeypatch):
    files = {"Dockerfile": "FROM scratch\n", "package.json": NODE_TS}
    message = _refused(files, monkeypatch, install="npm ci")
    assert "do not apply to the Dockerfile build" in message and "set Build with to Buildpacks" in message
    session = _build(files, monkeypatch, start="node server.js")
    assert "LP_PROCFILE" not in _env(session) and "LP_DOCKERFILE" in _env(session)


def test_the_api_refuses_install_and_build_commands_that_could_never_run(monkeypatch, buildpacks_off):
    from api.build_commands import CommandError, check_fits_strategy

    with pytest.raises(CommandError, match="not enabled on this Launchpad"):
        check_fits_strategy("auto", BuildCommands(install="npm ci"))
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")
    with pytest.raises(CommandError, match="only apply to builds without a Dockerfile"):
        check_fits_strategy("dockerfile", BuildCommands(build="npm run build"))
    check_fits_strategy("auto", BuildCommands(build="npm run build"))
    check_fits_strategy("dockerfile", BuildCommands(start="node server.js"))


def test_a_target_whose_builder_cannot_run_buildpacks_refuses_install_and_build_but_not_start(monkeypatch):
    class Backend:
        id = "stub"
        supports_buildpacks = False

        def start(self, *_a):
            return "started"

    monkeypatch.setattr(registry, "_environment_for", lambda _i: SimpleNamespace(ecr_repository_url="x/y"))
    monkeypatch.setattr(registry.ECRClient, "repository_name_from_url", staticmethod(lambda _u: "y"))
    monkeypatch.setattr(registry, "gate_mismatch", lambda _i: False)
    monkeypatch.setattr(registry, "select_backend", lambda _i, _e: Backend())

    def start(**fields):
        app = SimpleNamespace(name="a", build_context="", dockerfile_path="Dockerfile", build_strategy="auto", port=8080, **fields)
        return registry.start_build(app, SimpleNamespace(), "a" * 40)

    assert start(start_command="node server.js") == "started"
    with pytest.raises(BuildError, match="Install and Build commands need builds without a Dockerfile"):
        start(build_command="npm run build")


# -- what the runtime passes ---------------------------------------------------------------------

@pytest.mark.parametrize("command,argv", [
    ("node server.js", ["node", "server.js"]),
    ('node "a b.js"', ["node", "a b.js"]),
    ("sh -c 'echo $PORT && exec node x.js'", ["sh", "-c", "echo $PORT && exec node x.js"]),
    ("gunicorn app:app --bind 0.0.0.0:$PORT", ["gunicorn", "app:app", "--bind", "0.0.0.0:$PORT"]),
    ("", None),
])
def test_the_runtime_command_is_an_argument_vector_for_a_dockerfile_image(command, argv):
    app = SimpleNamespace(start_command=command, metadata={})
    assert runtime_command(app) == argv


def test_a_buildpacks_image_starts_through_its_procfile_so_the_runtime_passes_nothing():
    app = SimpleNamespace(start_command="node server.js", metadata={"build_method": "buildpacks"})
    assert runtime_command(app) is None


@pytest.mark.parametrize("args", [
    ["node", "a b.js"],
    ["sh", "-c", "echo $PORT; rm -rf / #"],
    ["node", "it's.js", '"quoted"', "$(reboot)", "`id`", "a\nb"],
])
def test_ec2_passes_each_argument_as_one_shell_word_after_the_image(args):
    script = container_script(
        image="123456789012.dkr.ecr.us-east-1.amazonaws.com/r:t", registry="123456789012.dkr.ecr.us-east-1.amazonaws.com",
        region="us-east-1", port=8080, log_group="g", stream="s", env={"A": "b c"}, args=args,
    )
    run_start = script.index("docker run -d")
    run_line = script[run_start:script.index(" >/dev/null", run_start)]
    words = shlex.split(run_line)
    image_at = words.index("123456789012.dkr.ecr.us-east-1.amazonaws.com/r:t")
    assert words[image_at + 1:] == args
    assert subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False).returncode == 0


def test_ec2_without_a_start_command_runs_the_image_as_built():
    script = container_script(
        image="i:t", registry="r", region="us-east-1", port=8080, log_group="g", stream="s", env={},
    )
    assert "i:t >/dev/null" in script


@pytest.mark.django_db
def test_ecs_passes_a_web_apps_start_command_as_the_containers_command(monkeypatch, calls):  # noqa: F811
    from api.mock.mock_session import MockSession
    from api.models import Environment
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = make_app("ecs_fargate", "web", start_command='node "a b.js"')
    session = MockSession(region="us-east-1", account_id="123456789012", infra_id=str(app.infrastructure_id))
    ApplicationDeploymentService()._create_task_definition(
        session, app, Environment.objects.get(infrastructure=app.infrastructure), resolved_sha="a" * 40,
    )
    [task] = _named(calls, "register_task_definition")
    assert task["containerDefinitions"][0]["command"] == ["node", "a b.js"]


@pytest.mark.django_db
def test_ecs_leaves_the_command_alone_for_a_buildpacks_image(monkeypatch, calls):  # noqa: F811
    from api.mock.mock_session import MockSession
    from api.models import Environment
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = make_app("ecs_fargate", "web", start_command="node server.js", metadata={"build_method": "buildpacks"})
    session = MockSession(region="us-east-1", account_id="123456789012", infra_id=str(app.infrastructure_id))
    ApplicationDeploymentService()._create_task_definition(
        session, app, Environment.objects.get(infrastructure=app.infrastructure), resolved_sha="a" * 40,
    )
    [task] = _named(calls, "register_task_definition")
    assert "command" not in task["containerDefinitions"][0]


@pytest.mark.django_db
def test_kubernetes_passes_a_web_apps_start_command_as_the_containers_args(monkeypatch):
    app = make_app("eks", "web", start_command="sh -c 'exec node \"a b.js\"'")
    deploy(app, monkeypatch)
    pod = _k8s_objects(app)[("deployment", "app-nightly", "nightly")].spec.template.spec
    app_container = next(c for c in pod.containers if c.name == "nightly-app")
    assert app_container.args == ["sh", "-c", 'exec node "a b.js"']
    assert app_container.command is None


@pytest.mark.django_db
def test_kubernetes_runs_the_image_as_built_when_no_start_command_is_set(monkeypatch):
    app = make_app("eks", "web", start_command=None)
    deploy(app, monkeypatch)
    pod = _k8s_objects(app)[("deployment", "app-nightly", "nightly")].spec.template.spec
    assert next(c for c in pod.containers if c.name == "nightly-app").args is None


@pytest.mark.django_db
def test_a_completed_build_records_how_the_image_was_built(monkeypatch):
    from api.build_commands import BUILD_METHOD_KEY
    from api.builds.port import BuildResult
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = make_app("ecs_fargate", "web")
    monkeypatch.setattr(registry, "wait_for_build", lambda _h, _t=None: BuildResult("t", "a" * 40, None, method="buildpacks"))
    ApplicationDeploymentService()._wait_for_platform_build(app, SimpleNamespace())
    app.refresh_from_db()
    assert app.metadata[BUILD_METHOD_KEY] == "buildpacks"
    assert runtime_command(app) is None


# -- what the new-application wizard is told -----------------------------------------------------

def _summary(files):
    from api.builds.preflight import preflight_summary

    paths = sorted(files)
    return preflight_summary(paths, [], lambda name: files.get(name))


def test_the_wizard_summary_names_the_default_commands_and_which_ones_can_be_overridden():
    node = _summary({
        "package.json": '{"scripts":{"start":"node server.js"},"dependencies":{"express":"4"}}',
        "package-lock.json": "{}", "server.js": "",
    })
    assert node["commands"] == {"install": "npm ci", "build": "", "start": "npm start"}
    assert node["overridable"] == ["install", "build", "start"]
    python = _summary({"requirements.txt": "flask\ngunicorn\n", "app.py": "app = Flask(__name__)\n"})
    assert python["commands"]["start"] == "gunicorn app:app --bind 0.0.0.0:$PORT"
    assert python["overridable"] == ["start"]


def test_the_wizard_summary_says_a_start_command_would_make_a_refused_repository_deployable():
    refused = _summary({"package.json": NODE_NO_START})
    assert refused["deployable"] is False and refused["fixable_by"] == "start_command"
    assert "Set a Start command in Advanced settings" in refused["fix"] or "Start command in Advanced settings" in refused["fix"]
    assert _summary({"index.html": ""})["fixable_by"] == ""


def test_the_no_start_entry_hint_links_to_the_start_command_field():
    for message in (
        "This Node.js project has no start script and no server file (server.js, app.js, main.js or index.js).",
        "Launchpad found Python requirements but nothing that says how to start the app.",
        "could not find app in /workspace",
    ):
        hint = explain_failure(message, "aws", "build")
        assert hint["code"] == "buildpacks_no_start_entry"
        assert hint["action"] == {"label": "Set a Start command in Advanced settings", "field": "start_command"}
        assert any("Start command" in step for step in hint["steps"])


# -- the placeholder server file for a Node.js project that cannot start by itself ---------------

def test_a_node_project_with_nothing_to_start_gets_a_placeholder_so_the_buildpack_runs_it(monkeypatch):
    files = {"package.json": NODE_NO_START, "src/web.js": ""}
    assert _env(_build(files, monkeypatch, start="node src/web.js"))["LP_PLACEHOLDER_ENTRY"] == "server.js"


def test_the_placeholder_never_takes_the_name_of_a_file_the_command_runs(monkeypatch):
    files = {"package.json": NODE_NO_START}
    assert _env(_build(files, monkeypatch, start="node server.js"))["LP_PLACEHOLDER_ENTRY"] == "app.js"
    assert _env(_build(files, monkeypatch, start="sh -c 'node server.js || node app.js'"))["LP_PLACEHOLDER_ENTRY"] == "main.js"


@pytest.mark.parametrize("files", [
    {"package.json": '{"scripts":{"start":"node x.js"}}'},
    {"package.json": NODE_NO_START, "index.mjs": ""},
    {"package.json": NODE_NO_START, "main.js": ""},
])
def test_no_placeholder_when_the_buildpack_already_finds_something_to_start(monkeypatch, files):
    assert "LP_PLACEHOLDER_ENTRY" not in _env(_build(files, monkeypatch, start="node other.js"))


def test_no_placeholder_for_python_or_without_a_start_command(monkeypatch):
    assert "LP_PLACEHOLDER_ENTRY" not in _env(_build(PY_PLAIN, monkeypatch, start="gunicorn app:app"))
    assert "LP_PLACEHOLDER_ENTRY" not in _env(_build({"package.json": '{"scripts":{"start":"node x.js"}}'}, monkeypatch))


def test_the_placeholder_is_written_only_when_the_file_is_missing(tmp_path):
    from aws.codebuild_buildpacks import WRITE_PLACEHOLDER_COMMAND

    env = {"LP_PLACEHOLDER_ENTRY": "server.js", "PATH": "/usr/bin:/bin"}
    subprocess.run(["bash", "-c", WRITE_PLACEHOLDER_COMMAND], cwd=tmp_path, env=env, check=True)
    assert (tmp_path / "server.js").read_text().startswith("// Launchpad placeholder")
    (tmp_path / "server.js").write_text("real();\n")
    subprocess.run(["bash", "-c", WRITE_PLACEHOLDER_COMMAND], cwd=tmp_path, env=env, check=True)
    assert (tmp_path / "server.js").read_text() == "real();\n"
    other = tmp_path / "empty"
    other.mkdir()
    subprocess.run(["bash", "-c", WRITE_PLACEHOLDER_COMMAND], cwd=other, env={"PATH": "/usr/bin:/bin"}, check=True)
    assert list(other.iterdir()) == []
