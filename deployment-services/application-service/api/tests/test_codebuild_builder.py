"""The in-account AWS builder (aws/codebuild_builder.py) against stubbed boto3 clients: the
source goes to the infrastructure's own bucket (owner-pinned), the build starts on its own
project with every per-build value as a quoted env override, the pushed digest comes from
ECR, logs come from the infrastructure's log group, and every failure reads as something
the customer can act on. No call uses a Launchpad platform credential."""
import io
import tarfile
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import aws.codebuild_builder as cb_mod
import pytest
from botocore.exceptions import ClientError
from shared.errors.failure_hints import explain_failure

from api.builds.port import BuildError, BuildRequest

ACCOUNT_ID = "123456789012"
PROJECT = "infra-11111111-abcd1234-build"
BUCKET = f"infra-11111111-abcd1234-build-src-{ACCOUNT_ID}"
LOG_GROUP = "/launchpad/build/infra-11111111-abcd1234"
BUILD_UUID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
DESTINATION = f"{ACCOUNT_ID}.dkr.ecr.us-east-1.amazonaws.com/infra-x-repo:my-app-{'a' * 40}"


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "StartBuild")


class _Session:
    def __init__(self):
        self.clients = {name: MagicMock(name=name) for name in ("s3", "codebuild", "logs", "ecr")}
        self.clients["codebuild"].start_build.return_value = {"build": {"id": f"{PROJECT}:{BUILD_UUID}"}}

    def client(self, name, config=None):
        return self.clients[name]


@pytest.fixture
def session(monkeypatch):
    fake = _Session()
    calls = []

    def _create(infrastructure, config=None):
        calls.append(infrastructure)
        return fake

    monkeypatch.setattr(cb_mod, "create_boto3_session", _create)
    monkeypatch.setattr(cb_mod.time, "sleep", lambda _s: None)

    def _fetch(application, sha, dest):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as tar:
            for name in ("acme-widgets-abc/Dockerfile", "acme-widgets-abc/services/api/Dockerfile", "acme-widgets-abc/README.md"):
                info = tarfile.TarInfo(name)
                info.size = 0
                tar.addfile(info, io.BytesIO(b""))
        with open(dest, "wb") as f:
            f.write(data.getvalue())
        return str(dest)

    monkeypatch.setattr(cb_mod, "fetch_source_tarball", _fetch)
    ecr = MagicMock()
    ecr.get_image_digest.return_value = "sha256:" + "b" * 64
    monkeypatch.setattr(cb_mod, "ECRClient", lambda _session: ecr)
    fake.ecr_client = ecr
    fake.sessions_for = calls
    return fake


def _infra():
    return SimpleNamespace(id=uuid.uuid4(), code=ACCOUNT_ID, is_mock=False)


def _env():
    return SimpleNamespace(build_project=PROJECT, build_source_bucket=BUCKET, build_log_group=LOG_GROUP)


def _request(build_context="", dockerfile_path="Dockerfile"):
    return BuildRequest(
        build_id=uuid.uuid4().hex, sha="a" * 40, repository_name="infra-x-repo",
        image_tag=f"my-app-{'a' * 40}", destination=DESTINATION,
        build_context=build_context, dockerfile_path=dockerfile_path,
    )


def _start(session, **request_kwargs):
    app = SimpleNamespace(id=uuid.uuid4(), name="my-app")
    infra = _infra()
    request = _request(**request_kwargs)
    return cb_mod.CodeBuildBuilder().start(app, infra, _env(), request), request


def _env_overrides(session):
    kwargs = session.clients["codebuild"].start_build.call_args.kwargs
    return {e["name"]: e["value"] for e in kwargs["environmentVariablesOverride"]}, kwargs


def test_start_stages_source_in_the_infrastructures_bucket_and_starts_its_project(session):
    handle, request = _start(session)

    upload = session.clients["s3"].upload_file.call_args
    assert upload.args[1] == BUCKET
    assert upload.args[2] == f"sources/{request.build_id}/source.tar.gz"
    assert upload.kwargs["ExtraArgs"]["ExpectedBucketOwner"] == ACCOUNT_ID

    overrides, kwargs = _env_overrides(session)
    assert kwargs["projectName"] == PROJECT
    assert kwargs["idempotencyToken"] == request.build_id
    assert overrides == {
        "LP_SOURCE_URI": f"s3://{BUCKET}/sources/{request.build_id}/source.tar.gz",
        "LP_CONTEXT_DIR": "acme-widgets-abc",
        "LP_DOCKERFILE": "Dockerfile",
        "LP_IMAGE": DESTINATION,
    }
    assert all(e["type"] == "PLAINTEXT" for e in kwargs["environmentVariablesOverride"])
    assert handle.task_ref == f"cb:{BUILD_UUID}"
    assert len(handle.task_ref) <= 64
    assert handle.state["codebuild_id"] == f"{PROJECT}:{BUILD_UUID}"


def test_monorepo_context_and_dockerfile_are_relative_to_the_context(session):
    _start(session, build_context="services/api", dockerfile_path="services/api/Dockerfile")
    overrides, _ = _env_overrides(session)
    assert overrides["LP_CONTEXT_DIR"] == "acme-widgets-abc/services/api"
    assert overrides["LP_DOCKERFILE"] == "Dockerfile"


@pytest.mark.parametrize("context,dockerfile", [("../etc", "Dockerfile"), ("api", "../../Dockerfile"), ("a\nb", "Dockerfile")])
def test_paths_escaping_the_repository_are_refused_before_anything_is_uploaded(session, context, dockerfile):
    with pytest.raises(BuildError, match="plain relative path"):
        _start(session, build_context=context, dockerfile_path=dockerfile)
    session.clients["s3"].upload_file.assert_not_called()
    session.clients["codebuild"].start_build.assert_not_called()


def test_timeout_override_follows_the_build_timeout(session, settings):
    settings.BUILD_TIMEOUT_SECONDS = 1800
    _start(session)
    _, kwargs = _env_overrides(session)
    assert kwargs["timeoutInMinutesOverride"] == 30


def test_concurrency_quota_reads_as_an_actionable_message_and_cleans_up(session):
    session.clients["codebuild"].start_build.side_effect = _client_error("AccountLimitExceededException")
    with pytest.raises(BuildError) as excinfo:
        _start(session)
    assert "Service Quotas" in str(excinfo.value)
    deleted = session.clients["s3"].delete_object.call_args.kwargs
    assert deleted["Bucket"] == BUCKET and deleted["ExpectedBucketOwner"] == ACCOUNT_ID


@pytest.mark.parametrize("code", ["ResourceNotFoundException", "AccessDeniedException"])
def test_missing_project_or_grant_points_at_refresh_policy(session, code):
    session.clients["codebuild"].start_build.side_effect = _client_error(code)
    with pytest.raises(BuildError, match="Refresh policy"):
        _start(session)


STREAM = f"build/{BUILD_UUID}"


def _build(status, phases=None):
    return {"builds": [{
        "id": f"{PROJECT}:{BUILD_UUID}", "buildStatus": status, "phases": phases or [],
        "logs": {"groupName": LOG_GROUP, "streamName": STREAM},
    }]}


def test_wait_polls_until_done_returns_the_ecr_digest_and_deletes_the_source(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.side_effect = [_build("IN_PROGRESS"), _build("SUCCEEDED")]

    result = cb_mod.CodeBuildBuilder().wait(handle, timeout=600)

    assert result.image_digest == "sha256:" + "b" * 64
    assert result.resolved_sha == handle.sha
    session.ecr_client.get_image_digest.assert_called_once_with("infra-x-repo", handle.image_tag)
    session.clients["s3"].delete_object.assert_called_once()


def test_failed_build_reports_the_docker_hub_rate_limit_from_its_own_log_stream(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED")
    session.clients["logs"].get_log_events.return_value = {
        "events": [{"message": "ERROR: toomanyrequests: You have reached your pull rate limit"}],
    }
    with pytest.raises(BuildError, match="Docker Hub rate limit"):
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    read = session.clients["logs"].get_log_events.call_args.kwargs
    assert read["logGroupName"] == LOG_GROUP
    assert read["logStreamName"] == STREAM
    session.clients["s3"].delete_object.assert_called_once()


def test_failed_build_without_logs_names_the_failed_phase(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED", phases=[
        {"phaseType": "PROVISIONING", "phaseStatus": "SUCCEEDED"},
        {"phaseType": "BUILD", "phaseStatus": "FAILED", "contexts": [{"message": "COMMAND_EXECUTION_ERROR: exit 1"}]},
    ])
    session.clients["logs"].get_log_events.return_value = {"events": []}
    with pytest.raises(BuildError, match="Build failed in BUILD: COMMAND_EXECUTION_ERROR"):
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)


TRAILING_NOISE = [
    "[Container] 2026/12/30 10:00:05 Phase complete: BUILD State: FAILED",
    "[Container] 2026/12/30 10:00:05 Phase context status code: COMMAND_EXECUTION_ERROR Message: Error while executing command: docker build -t app . Reason: exit status 1",
    "[Container] 2026/12/30 10:00:06 Entering phase POST_BUILD",
    "[Container] 2026/12/30 10:00:06 Phase complete: POST_BUILD State: SUCCEEDED",
    "[Container] 2026/12/30 10:00:06 Phase context status code:  Message: ",
    "[Container] 2026/12/30 10:00:06 Expanding base directory path: .",
    "[Container] 2026/12/30 10:00:06 Assembling file list",
    "[Container] 2026/12/30 10:00:06 Report auto-discover phase",
    "[Container] 2026/12/30 10:00:07 Phase complete: UPLOAD_ARTIFACTS State: SUCCEEDED",
    "[Container] 2026/12/30 10:00:07 Phase context status code:  Message: ",
]


def _events(*messages):
    return {"events": [{"message": m} for m in messages]}


def test_failed_docker_build_shows_the_phase_and_the_failing_step_not_the_trailing_noise(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED", phases=[
        {"phaseType": "BUILD", "phaseStatus": "FAILED", "contexts": [
            {"statusCode": "COMMAND_EXECUTION_ERROR", "message": "Error while executing command: docker build. Reason: exit status 1"},
        ]},
    ])
    earlier = [f"#{i} step output" for i in range(40)]
    session.clients["logs"].get_log_events.return_value = _events(
        *earlier,
        "#12 ERROR: process \"/bin/sh -c npm ci\" did not complete successfully: exit code: 1",
        "[Container] 2026/12/30 10:00:05 Command did not exit successfully docker build -t app . exit status 1",
        *TRAILING_NOISE,
    )
    with pytest.raises(BuildError) as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    message = str(excinfo.value)
    assert message.startswith("Build failed in BUILD: COMMAND_EXECUTION_ERROR: Error while executing command")
    assert "npm ci" in message
    assert "exit status 1" in message
    assert "Expanding base directory" not in message
    assert "UPLOAD_ARTIFACTS" not in message
    assert "#5 step output" not in message
    assert explain_failure(message, "aws", "build")["code"] == "docker_build_step_failed"


@pytest.mark.parametrize("log,code", [
    ("npm ERR! code ERESOLVE", "build_npm_install_failed"),
    ("ERROR: No matching distribution found for foo==9", "build_pip_install_failed"),
    ("FATAL ERROR: JavaScript heap out of memory", "build_out_of_memory"),
    ("ERROR: failed to detect: no buildpacks participating", "buildpacks_build_failed"),
    ("failed to read dockerfile: open Dockerfile: no such file or directory", "dockerfile_missing"),
])
def test_common_build_failure_causes_get_a_plain_language_hint(session, log, code):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED", phases=[
        {"phaseType": "BUILD", "phaseStatus": "FAILED"},
    ])
    session.clients["logs"].get_log_events.return_value = _events(
        log, "Command did not exit successfully docker build exit status 1", *TRAILING_NOISE,
    )
    with pytest.raises(BuildError) as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert explain_failure(str(excinfo.value), "aws", "build")["code"] == code


def test_failed_pack_build_surfaces_the_buildpack_error_from_the_middle_of_the_log(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED", phases=[
        {"phaseType": "BUILD", "phaseStatus": "FAILED", "contexts": [
            {"statusCode": "COMMAND_EXECUTION_ERROR", "message": "Error while executing command: /tmp/lp-pack/pack build app. Reason: exit status 51"},
        ]},
    ])
    after = [f"[Container] 2026/12/30 10:01:{i % 60:02d} cleaning up step {i}" for i in range(40)]
    session.clients["logs"].get_log_events.return_value = _events(
        "===> DETECTING",
        "3 of 5 buildpacks participating",
        "paketo-buildpacks/node-engine 4.1.0",
        "===> BUILDING",
        "paketo-buildpacks/node-start@2.8.2: could not find app in /workspace: expected one of server.js | server.cjs | index.js",
        "err:  paketo-buildpacks/node-start@2.8.2 (1)",
        "ERROR: failed to build: exit status 1",
        *after,
        *TRAILING_NOISE,
    )
    with pytest.raises(BuildError) as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    message = str(excinfo.value)
    assert message.startswith("Build failed in BUILD: COMMAND_EXECUTION_ERROR")
    assert "could not find app in /workspace" in message
    assert "err:  paketo-buildpacks/node-start@2.8.2 (1)" in message
    hint = explain_failure(message, "aws", "build")
    assert hint["code"] == "buildpacks_no_start_entry"
    assert "start" in hint["next_step"].lower()


def test_a_timed_out_build_names_the_phase_and_says_it_timed_out(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("TIMED_OUT", phases=[
        {"phaseType": "BUILD", "phaseStatus": "TIMED_OUT"},
    ])
    session.clients["logs"].get_log_events.return_value = _events("#7 compiling...", "#8 still compiling...")
    with pytest.raises(BuildError, match="Build failed in BUILD: timed out") as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert "still compiling" in str(excinfo.value)


def test_a_failed_post_build_push_is_named_even_though_build_succeeded(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED", phases=[
        {"phaseType": "BUILD", "phaseStatus": "SUCCEEDED"},
        {"phaseType": "POST_BUILD", "phaseStatus": "FAILED", "contexts": [
            {"statusCode": "COMMAND_EXECUTION_ERROR", "message": "Error while executing command: docker push. Reason: exit status 1"},
        ]},
    ])
    session.clients["logs"].get_log_events.return_value = _events(
        "[Container] Phase complete: BUILD State: SUCCEEDED",
        "denied: User is not authorized to perform: ecr:InitiateLayerUpload",
        "[Container] Command did not exit successfully docker push exit status 1",
        "[Container] Phase complete: POST_BUILD State: FAILED",
        *TRAILING_NOISE[2:],
    )
    with pytest.raises(BuildError) as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    message = str(excinfo.value)
    assert message.startswith("Build failed in POST_BUILD: COMMAND_EXECUTION_ERROR")
    assert "ecr:InitiateLayerUpload" in message
    assert "Expanding" not in message


def test_a_phase_message_is_redacted_too(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED", phases=[
        {"phaseType": "BUILD", "phaseStatus": "FAILED", "contexts": [{"message": "AWS_ACCESS_KEY_ID=AKIAABCDEFGHIJKLMNOP"}]},
    ])
    session.clients["logs"].get_log_events.return_value = _events()
    with pytest.raises(BuildError) as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert "AKIAABCDEFGHIJKLMNOP" not in str(excinfo.value)


def test_timeout_stops_the_build(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("IN_PROGRESS")
    with pytest.raises(BuildError, match="timed out"):
        cb_mod.CodeBuildBuilder().wait(handle, timeout=-1)
    session.clients["codebuild"].stop_build.assert_called_once_with(id=f"{PROJECT}:{BUILD_UUID}")
    session.clients["s3"].delete_object.assert_called_once()


def test_every_session_is_the_infrastructures_assumed_role(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("SUCCEEDED")
    cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert session.sessions_for and all(i is handle.infrastructure for i in session.sessions_for)
    assert not hasattr(cb_mod, "boto3")


@pytest.fixture
def infra_with_builder(schema_db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
    infra = Infrastructure.objects.create(
        id=uuid.uuid4(), user=user, name="i", cloud_provider="aws", code=ACCOUNT_ID,
    )
    Environment.objects.create(id=uuid.uuid4(), infrastructure=infra, build_project=PROJECT, build_log_group=LOG_GROUP)
    return SimpleNamespace(infrastructure=infra)


@pytest.mark.django_db
def test_log_source_reads_where_codebuild_says_the_build_logs(session, infra_with_builder):
    session.clients["codebuild"].batch_get_builds.return_value = {"builds": [{
        "id": f"{PROJECT}:7", "logs": {"groupName": LOG_GROUP, "streamName": "2026/12/11/x/7"},
    }]}

    source = cb_mod.CodeBuildBuilder().log_source(infra_with_builder, "cb:7", config=None)

    session.clients["codebuild"].batch_get_builds.assert_called_once_with(ids=[f"{PROJECT}:7"])
    assert source.log_group == LOG_GROUP
    assert source.streams == (("build", "2026/12/11/x/7"),)
    assert source.logs_client is session.clients["logs"]


@pytest.mark.django_db
def test_log_source_before_the_build_reports_a_stream_uses_the_aws_stream_name(session, infra_with_builder):
    session.clients["codebuild"].batch_get_builds.return_value = {"builds": [{"id": f"{PROJECT}:{BUILD_UUID}"}]}
    source = cb_mod.CodeBuildBuilder().log_source(infra_with_builder, f"cb:{BUILD_UUID}", config=None)
    assert source.log_group == LOG_GROUP
    assert source.streams == (("build", f"build/{BUILD_UUID}"),)


def test_a_transient_status_error_is_retried(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.side_effect = [
        _client_error("ThrottlingException"), _build("IN_PROGRESS"), _build("SUCCEEDED"),
    ]
    result = cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert result.image_digest
    session.clients["codebuild"].stop_build.assert_not_called()


def test_losing_track_of_a_build_stops_it_before_its_source_is_deleted(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.side_effect = _client_error("AccessDeniedException")
    order = []
    session.clients["codebuild"].stop_build.side_effect = lambda **_: order.append("stop")
    session.clients["s3"].delete_object.side_effect = lambda **_: order.append("delete")
    with pytest.raises(BuildError, match="it was stopped"):
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert order == ["stop", "delete"]


def test_the_failure_summary_redacts_credentials(session):
    handle, _ = _start(session)
    session.clients["codebuild"].batch_get_builds.return_value = _build("FAILED")
    session.clients["logs"].get_log_events.return_value = {
        "events": [{"message": "export AWS_ACCESS_KEY_ID=AKIAABCDEFGHIJKLMNOP"}, {"message": "boom"}],
    }
    with pytest.raises(BuildError) as excinfo:
        cb_mod.CodeBuildBuilder().wait(handle, timeout=600)
    assert "AKIAABCDEFGHIJKLMNOP" not in str(excinfo.value)
