"""Builds without a Dockerfile (Paketo buildpacks through the pack CLI): off unless
BUILDPACKS_ENABLED, a Dockerfile wins unless the app picks buildpacks, the CodeBuild buildspec
pins and verifies its toolchain and passes no application secret, targets that cannot do it
say so, and the platform flag and strategy are visible through the API."""
import io
import re
import tarfile
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import aws.codebuild_builder as cb_mod
import pytest
from aws.codebuild_buildpacks import render_buildspec
from shared.buildpacks import (
    BUILDER_IMAGE,
    PACK_SHA256,
    PACK_URL,
    RUN_IMAGE,
    SUPPORTED_STACKS,
    capability,
)
from shared.errors.failure_hints import explain_failure

from api.builds import registry
from api.builds.port import BuildError, BuildRequest
from api.tests.org_authz_support import (
    add_member,
    call_class_view,
    make_org,
    make_stack,
    token_user,
)

ACCOUNT_ID = "123456789012"
DESTINATION = f"{ACCOUNT_ID}.dkr.ecr.us-east-1.amazonaws.com/infra-x-repo:my-app-{'a' * 40}"
TOP = "acme-widgets-abc"


@pytest.fixture
def buildpacks_on(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")


@pytest.fixture(autouse=True)
def buildpacks_default_off(monkeypatch):
    monkeypatch.delenv("BUILDPACKS_ENABLED", raising=False)


def _tarball(files):
    """`files` is a list of names (empty files) or a {name: text} dict."""
    contents = files if isinstance(files, dict) else {name: "" for name in files}
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for name, text in contents.items():
            body = text.encode()
            info = tarfile.TarInfo(f"{TOP}/{name}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return data.getvalue()


class _Session:
    def __init__(self):
        self.clients = {name: MagicMock(name=name) for name in ("s3", "codebuild", "logs", "ecr")}
        self.clients["codebuild"].start_build.return_value = {"build": {"id": "proj:" + str(uuid.uuid4())}}

    def client(self, name, config=None):
        return self.clients[name]


def _builder(monkeypatch, files):
    session = _Session()
    monkeypatch.setattr(cb_mod, "create_boto3_session", lambda _i, config=None: session)

    def _fetch(_app, _sha, dest):
        with open(dest, "wb") as f:
            f.write(_tarball(files))

    monkeypatch.setattr(cb_mod, "fetch_source_tarball", _fetch)
    return session


def _start(files, monkeypatch, strategy="auto", port=8080, build_context=""):
    session = _builder(monkeypatch, files)
    request = BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="infra-x-repo", image_tag="my-app-" + "a" * 40,
        destination=DESTINATION, build_context=build_context, dockerfile_path="Dockerfile",
        build_strategy=strategy, port=port,
    )
    infra = SimpleNamespace(id=uuid.uuid4(), code=ACCOUNT_ID, is_mock=False)
    env = SimpleNamespace(build_project="proj", build_source_bucket="bucket", build_log_group="g")
    handle = cb_mod.CodeBuildBuilder().start(SimpleNamespace(id=uuid.uuid4(), name="my-app"), infra, env, request)
    return session.clients["codebuild"].start_build.call_args.kwargs, handle


# -- the buildspec ---------------------------------------------------------------------------

def _commands():
    return [line.strip()[2:] for line in render_buildspec().splitlines() if line.strip().startswith("- ")]


def test_buildspec_verifies_pack_before_it_runs_and_pins_every_image_by_digest():
    commands = "\n".join(_commands())
    assert PACK_URL in commands
    verify = commands.index(f"{PACK_SHA256}  /tmp/pack.tgz")
    assert commands.index("sha256sum -c -", verify) > verify
    assert verify < commands.index("tar -xzf /tmp/pack.tgz") < commands.index("--version")
    assert "@sha256:" in BUILDER_IMAGE and "@sha256:" in RUN_IMAGE
    assert BUILDER_IMAGE in commands and RUN_IMAGE in commands
    assert ":latest" not in commands


def test_buildspec_downloads_nothing_into_a_shell_and_never_prints_the_environment():
    commands = "\n".join(_commands())
    assert not re.search(r"\|\s*(sudo\s+)?(ba|z)?sh\b", commands)
    for forbidden in ("set -x", "printenv", "--verbose", "--env-file"):
        assert forbidden not in commands
    assert "env |" not in commands and "export -p" not in commands
    assert commands.count("--env ") == 2 and commands.count("--buildpack ") == 1 and "${LP_BP_ORDER:-}" in commands and '--env "BPE_DEFAULT_PORT=$LP_PORT"' in commands
    assert '--env "$kv"' in commands and "${LP_BP_ENV:-}" in commands


def test_buildspec_clears_the_cache_and_keeps_the_dockerfile_build_tag_convention():
    commands = "\n".join(_commands())
    assert "--clear-cache" in commands
    assert 'build "$LP_IMAGE"' in commands and 'docker push "$LP_IMAGE"' in commands
    assert "docker volume" in commands


def test_buildspec_is_valid_yaml_with_every_phase():
    from aws import codebuild_buildpacks as spec_mod

    yaml = pytest.importorskip("yaml")
    spec = yaml.safe_load(render_buildspec())
    assert spec["version"] == 0.2
    assert spec["phases"]["pre_build"]["commands"] == spec_mod.pre_build_commands()
    assert spec["phases"]["build"]["commands"] == spec_mod.build_commands()
    assert spec["phases"]["post_build"]["commands"] == spec_mod.post_build_commands()


# -- planning and the CodeBuild start --------------------------------------------------------

def test_flag_off_every_build_is_a_dockerfile_build_even_without_a_dockerfile(monkeypatch):
    kwargs, handle = _start(["package.json", "Dockerfile"], monkeypatch, strategy="buildpacks")
    assert "buildspecOverride" not in kwargs
    assert handle.state["method"] == "dockerfile"


def test_a_dockerfile_always_wins_in_auto(monkeypatch, buildpacks_on):
    kwargs, handle = _start(["Dockerfile", "package.json"], monkeypatch)
    assert "buildspecOverride" not in kwargs
    assert handle.state["method"] == "dockerfile"


def test_no_dockerfile_builds_with_buildpacks_and_names_what_was_detected(monkeypatch, buildpacks_on):
    kwargs, handle = _start(["go.mod", "main.go", "README.md"], monkeypatch, port=9000)
    assert kwargs["buildspecOverride"] == render_buildspec()
    overrides = {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}
    assert overrides == {
        "LP_SOURCE_URI": overrides["LP_SOURCE_URI"], "LP_CONTEXT_DIR": TOP, "LP_IMAGE": DESTINATION,
        "LP_PORT": "9000", "LP_DETECTED": "Go", "LP_BP_ENV": "", "LP_BP_ORDER": "", "LP_PROCFILE": "",
    }
    assert handle.state["method"] == "buildpacks"


def test_no_application_variable_reaches_the_build(monkeypatch, buildpacks_on):
    kwargs, _ = _start(["requirements.txt", "Procfile"], monkeypatch)
    assert {e["name"] for e in kwargs["environmentVariablesOverride"]} <= {
        "LP_SOURCE_URI", "LP_CONTEXT_DIR", "LP_IMAGE", "LP_PORT", "LP_DETECTED", "LP_BP_ENV", "LP_BP_ORDER", "LP_PROCFILE",
        "LP_WARNINGS", "LP_PLACEHOLDER_ENTRY"}


def test_choosing_buildpacks_beats_a_dockerfile(monkeypatch, buildpacks_on):
    kwargs, handle = _start(["Dockerfile", "package.json", "server.js"], monkeypatch, strategy="buildpacks")
    assert handle.state["method"] == "buildpacks"
    assert "buildspecOverride" in kwargs


def test_choosing_dockerfile_never_uses_buildpacks(monkeypatch, buildpacks_on):
    _, handle = _start(["package.json", "Dockerfile"], monkeypatch, strategy="dockerfile")
    assert handle.state["method"] == "dockerfile"


def test_the_context_root_is_what_detection_reads(monkeypatch, buildpacks_on):
    kwargs, _ = _start(["services/api/package.json", "services/api/server.js"], monkeypatch,
                       build_context="services/api")
    overrides = {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}
    assert overrides["LP_DETECTED"] == "Node.js" and overrides["LP_CONTEXT_DIR"] == f"{TOP}/services/api"


@pytest.mark.parametrize("files", [["README.md"], ["Cargo.toml", "src/main.rs"]])
def test_no_supported_language_is_a_plain_failure_before_anything_is_uploaded(monkeypatch, buildpacks_on, files):
    session = _builder(monkeypatch, files)
    request = BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="r", image_tag="t", destination=DESTINATION,
        build_context="", dockerfile_path="Dockerfile", build_strategy="auto",
    )
    infra = SimpleNamespace(id=uuid.uuid4(), code=ACCOUNT_ID, is_mock=False)
    env = SimpleNamespace(build_project="proj", build_source_bucket="bucket", build_log_group="g")
    with pytest.raises(BuildError) as raised:
        cb_mod.CodeBuildBuilder().start(SimpleNamespace(id=uuid.uuid4(), name="my-app"), infra, env, request)
    message = str(raised.value)
    assert "No supported language found" in message and "Add a Dockerfile" in message
    assert all(marker in message for marker in ("package.json", "requirements.txt", "go.mod", "pom.xml", "Gemfile"))
    session.clients["s3"].upload_file.assert_not_called()
    assert explain_failure(message, "aws", "build")["code"] == "buildpacks_no_language"


def test_the_listed_languages_are_the_ones_detection_reads():
    assert [s.id for s in SUPPORTED_STACKS] == [lang["id"] for lang in capability()["languages"]]


# -- the registry says so on targets that cannot do it ---------------------------------------

class _NoBuildpacksBackend:
    id = "stub"
    supports_buildpacks = False

    def start(self, *_a):
        return "started"


def _registry_start(monkeypatch, strategy):
    monkeypatch.setattr(registry, "_environment_for", lambda _i: SimpleNamespace(ecr_repository_url="x/y"))
    monkeypatch.setattr(registry.ECRClient, "repository_name_from_url", staticmethod(lambda _u: "y"))
    monkeypatch.setattr(registry, "gate_mismatch", lambda _i: False)
    monkeypatch.setattr(registry, "select_backend", lambda _i, _e: _NoBuildpacksBackend())
    app = SimpleNamespace(name="a", build_context="", dockerfile_path="Dockerfile", build_strategy=strategy, port=8080)
    return registry.start_build(app, SimpleNamespace(), "a" * 40)


def test_a_target_without_buildpacks_refuses_them_honestly(monkeypatch, buildpacks_on):
    with pytest.raises(BuildError, match="Buildpacks are not available on this target yet") as raised:
        _registry_start(monkeypatch, "buildpacks")
    assert explain_failure(str(raised.value), "gcp", "build")["code"] == "buildpacks_unavailable"


def test_a_target_without_buildpacks_still_builds_dockerfiles(monkeypatch, buildpacks_on):
    assert _registry_start(monkeypatch, "auto") == "started"
    assert _registry_start(monkeypatch, "dockerfile") == "started"


def test_with_the_flag_off_a_stored_buildpacks_choice_changes_nothing_on_other_targets(monkeypatch):
    assert _registry_start(monkeypatch, "buildpacks") == "started"


def test_every_backend_declares_whether_it_supports_buildpacks():
    backends = registry._backends()
    assert {i for i, b in backends.items() if b.supports_buildpacks} == {"simulated", "codebuild"}


def test_a_missing_dockerfile_on_a_cluster_or_brokered_build_mentions_buildpacks_only_when_on(
        tmp_path, monkeypatch):
    from api.builds.brokered import context_tarball

    source = tmp_path / "s.tar.gz"
    source.write_bytes(_tarball(["package.json"]))
    with pytest.raises(BuildError) as off:
        context_tarball(str(source), str(tmp_path / "c.tar.gz"), "", "Dockerfile")
    assert "buildpacks" not in str(off.value)
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")
    with pytest.raises(BuildError) as on:
        context_tarball(str(source), str(tmp_path / "c.tar.gz"), "", "Dockerfile")
    assert "not available on this target yet" in str(on.value)
    assert explain_failure(str(on.value), "gcp", "build")["code"] == "buildpacks_unavailable"


def test_docker_hub_rate_limits_read_as_a_buildpacks_problem_not_a_dockerfile_one():
    from api.builds.port import summarize_build_failure

    tail = "Error response from daemon: toomanyrequests: You have reached your pull rate limit."
    assert "Update your Dockerfile" in summarize_build_failure(tail)
    summary = summarize_build_failure(tail, buildpacks=True)
    assert "buildpacks builder image" in summary and "Update your Dockerfile" not in summary
    assert explain_failure(summary, "aws", "build")["code"] == "buildpacks_docker_hub_rate_limit"


# -- the API ----------------------------------------------------------------------------------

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


@pytest.mark.django_db
def test_create_defaults_to_auto_and_refuses_buildpacks_while_the_flag_is_off(factory, org):
    from api.models.application import Application

    assert _create(factory, org).status_code == 201
    assert Application.objects.get(name="fresh").build_strategy == "auto"
    refused = _create(factory, org, name="second", build_strategy="buildpacks")
    assert refused.status_code == 400 and "not enabled" in refused.data["error"]
    assert _create(factory, org, name="third", build_strategy="dockerfile").status_code == 201


@pytest.mark.django_db
def test_create_and_update_accept_buildpacks_once_enabled(factory, org, buildpacks_on):
    from api.models.application import Application

    assert _create(factory, org, build_strategy="buildpacks").status_code == 201
    app = Application.objects.get(name="fresh")
    assert app.build_strategy == "buildpacks"
    assert _patch(factory, org, app, {"build_strategy": "dockerfile"}).status_code == 200
    app.refresh_from_db()
    assert app.build_strategy == "dockerfile"
    assert _patch(factory, org, app, {"build_strategy": "nope"}).status_code == 400


@pytest.mark.django_db
def test_update_refuses_buildpacks_while_the_flag_is_off(factory, org):
    _, app = make_stack(organization=org)
    resp = _patch(factory, org, app, {"build_strategy": "buildpacks"})
    assert resp.status_code == 400 and "not enabled" in resp.data["error"]
