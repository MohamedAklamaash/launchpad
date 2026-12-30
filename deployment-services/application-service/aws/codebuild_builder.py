"""In-account image builds on AWS: the infrastructure's own CodeBuild project (created by the
customer-account Terraform module infra/aws/modules/build) builds and pushes the image with
its own service role. Launchpad only stages the source in the infrastructure's bucket and
starts, watches and reads the build, all through the assumed LaunchpadDeploymentRole."""
import logging
import math
import os
import tempfile
import time

from api.builds.buildpacks import plan_build
from api.builds.port import (
    BuildBackend,
    BuildError,
    BuildHandle,
    BuildResult,
    LogSource,
    build_timeout_seconds,
    context_and_dockerfile,
    summarize_build_failure,
    tarball_top_dir,
)
from api.sources.fetch import fetch_source_tarball
from botocore.exceptions import ClientError
from shared.buildpacks import STRATEGY_BUILDPACKS

from aws.codebuild_buildpacks import build_environment, render_buildspec
from aws.ecr import ECRClient
from aws.session import create_boto3_session, get_boto3_config

logger = logging.getLogger(__name__)

TASK_PREFIX = "cb:"
LOG_LABEL = "build"
DEFAULT_STREAM_PREFIX = "build"
SOURCE_PREFIX = "sources"
POLL_INTERVAL_SECONDS = 10
MAX_CONSECUTIVE_POLL_ERRORS = 5
LOG_EVENTS_READ = 400
_FAILED_PHASE_STATUSES = ("FAILED", "FAULT", "TIMED_OUT", "STOPPED")

QUOTA_MESSAGE = (
    "Your AWS account's CodeBuild concurrent-build limit is reached (new accounts can start "
    "at 0 or 1). Wait for running builds to finish, or request a higher \"Concurrently running "
    "builds\" quota for CodeBuild in Service Quotas, then deploy again."
)
PROJECT_MISSING_MESSAGE = (
    "The build project for this infrastructure is missing from your AWS account, or Launchpad "
    "may not use it. Run the Refresh policy snippet from the infrastructure page, then deploy again."
)

_IN_PROGRESS = "IN_PROGRESS"


def _suffix_of(build_id: str) -> str:
    return str(build_id).rsplit(":", 1)[-1]


def _log_location(build: dict) -> tuple[str | None, str | None]:
    logs = build.get("logs") or {}
    return logs.get("groupName"), logs.get("streamName")


def _failed_phase_header(build: dict) -> str | None:
    from api.services.build_logs_service import _sanitize_message

    failed = next((p for p in build.get("phases") or [] if p.get("phaseStatus") in _FAILED_PHASE_STATUSES), None)
    if not failed:
        return None
    contexts = "; ".join(
        f"{c['statusCode']}: {c['message']}" if c.get("statusCode") and c.get("message") else c.get("message") or c.get("statusCode") or ""
        for c in failed.get("contexts") or []
    ).strip("; ")
    detail = contexts or failed["phaseStatus"].replace("_", " ").lower()
    return _sanitize_message(f"Build failed in {failed.get('phaseType', 'a build phase')}: {detail}")


def _error_code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _build_inputs(plan, build, source_uri: str, context_dir: str, dockerfile: str) -> tuple[dict, str | None]:
    """The per-build env overrides and, for a build without a Dockerfile, the buildspec to run
    instead of the project's own."""
    if plan.method == STRATEGY_BUILDPACKS:
        env = build_environment(source_uri, context_dir, build.destination, build.port, plan.detected, plan.pack_env, plan.buildpack_order, plan.procfile, plan.warnings, plan.placeholder_entry)
        return env, render_buildspec()
    env = {"LP_SOURCE_URI": source_uri, "LP_CONTEXT_DIR": context_dir,
           "LP_DOCKERFILE": dockerfile, "LP_IMAGE": build.destination}
    return env, None


class CodeBuildBuilder(BuildBackend):
    id = "codebuild"
    task_prefix = TASK_PREFIX
    supports_buildpacks = True

    def _session(self, infrastructure, config=None):
        return create_boto3_session(infrastructure, config=config)

    def start(self, application, infrastructure, environment, build) -> BuildHandle:
        session = self._session(infrastructure)
        bucket = environment.build_source_bucket
        source_key = f"{SOURCE_PREFIX}/{build.build_id}/source.tar.gz"
        s3 = session.client("s3", config=get_boto3_config())

        with tempfile.TemporaryDirectory(prefix="lp-build-") as tmp_dir:
            tarball_path = os.path.join(tmp_dir, "source.tar.gz")
            fetch_source_tarball(application, build.sha, tarball_path)
            context_dir, dockerfile = context_and_dockerfile(
                tarball_top_dir(tarball_path), build.build_context, build.dockerfile_path,
            )
            plan = plan_build(build.build_strategy, tarball_path, context_dir, dockerfile, build.commands)
            s3.upload_file(
                tarball_path, bucket, source_key,
                ExtraArgs={"ExpectedBucketOwner": str(infrastructure.code), "ServerSideEncryption": "AES256"},
            )

        env, buildspec = _build_inputs(plan, build, f"s3://{bucket}/{source_key}", context_dir, dockerfile)
        try:
            build_id = self._start_project_build(session, environment.build_project, build.build_id, env, buildspec)
        except Exception:
            self._delete_source(s3, bucket, source_key, infrastructure)
            raise

        logger.info(
            "Started in-account build",
            extra={"infra_id": str(infrastructure.id), "app_id": str(application.id), "build_id": build.build_id},
        )
        return BuildHandle(
            build_id=build.build_id,
            task_ref=f"{TASK_PREFIX}{_suffix_of(build_id)}",
            infrastructure=infrastructure,
            application_id=str(application.id),
            repository_name=build.repository_name,
            image_tag=build.image_tag,
            sha=build.sha,
            destination=build.destination,
            is_mock=False,
            state={"codebuild_id": build_id, "bucket": bucket, "source_key": source_key,
                   "method": plan.method},
        )

    def _start_project_build(self, session, project: str, idempotency_token: str, env: dict,
                             buildspec: str | None = None) -> str:
        codebuild = session.client("codebuild", config=get_boto3_config())
        overrides = {"buildspecOverride": buildspec} if buildspec else {}
        try:
            response = codebuild.start_build(
                projectName=project,
                idempotencyToken=idempotency_token,
                timeoutInMinutesOverride=max(5, min(480, math.ceil(build_timeout_seconds() / 60))),
                environmentVariablesOverride=[
                    {"name": name, "value": value, "type": "PLAINTEXT"} for name, value in env.items()
                ],
                **overrides,
            )
        except ClientError as e:
            code = _error_code(e)
            if code == "AccountLimitExceededException":
                raise BuildError(QUOTA_MESSAGE) from None
            if code in ("ResourceNotFoundException", "AccessDeniedException"):
                raise BuildError(PROJECT_MISSING_MESSAGE) from None
            raise
        return response["build"]["id"]

    def wait(self, handle: BuildHandle, timeout: int) -> BuildResult:
        session = self._session(handle.infrastructure)
        codebuild = session.client("codebuild", config=get_boto3_config())
        s3 = session.client("s3", config=get_boto3_config())
        try:
            build = self._poll_until_done(codebuild, handle, timeout)
            if build.get("buildStatus") == "SUCCEEDED":
                return BuildResult(
                    image_tag=handle.image_tag, resolved_sha=handle.sha,
                    image_digest=self._pushed_digest(session, handle),
                    method=handle.state.get("method") or "dockerfile",
                )
            raise BuildError(self._failure_detail(session, build, handle.state.get("method")))
        finally:
            self._delete_source(s3, handle.state.get("bucket"), handle.state.get("source_key"), handle.infrastructure)

    def _poll_until_done(self, codebuild, handle: BuildHandle, timeout: int) -> dict:
        build_id = handle.state["codebuild_id"]
        start = time.time()
        errors = 0
        while True:
            try:
                builds = codebuild.batch_get_builds(ids=[build_id]).get("builds") or []
            except ClientError as e:
                errors += 1
                if errors < MAX_CONSECUTIVE_POLL_ERRORS and time.time() - start <= timeout:
                    logger.warning(f"Retrying build status read for {handle.build_id}: {_error_code(e)}")
                    time.sleep(POLL_INTERVAL_SECONDS)
                    continue
                self._stop(codebuild, handle)
                raise BuildError(
                    f"Lost track of build {handle.build_id} in your account ({_error_code(e) or 'error'}); it was stopped"
                ) from None
            errors = 0
            if not builds:
                raise BuildError(f"Build {handle.build_id} was not found in your account")
            build = builds[0]
            if build.get("buildStatus") != _IN_PROGRESS:
                return build
            if time.time() - start > timeout:
                self._stop(codebuild, handle)
                raise BuildError(f"Build {handle.build_id} timed out after {timeout} seconds")
            time.sleep(POLL_INTERVAL_SECONDS)

    def _stop(self, codebuild, handle: BuildHandle) -> None:
        try:
            codebuild.stop_build(id=handle.state["codebuild_id"])
        except ClientError as e:
            logger.warning(f"Could not stop build {handle.build_id}: {_error_code(e)}")

    def _pushed_digest(self, session, handle: BuildHandle) -> str | None:
        try:
            return ECRClient(session).get_image_digest(handle.repository_name, handle.image_tag)
        except Exception as e:
            logger.warning(f"Could not resolve pushed image digest for build {handle.build_id}: {e}")
            return None

    def _failure_detail(self, session, build: dict, method: str | None = None) -> str:
        header = _failed_phase_header(build)
        tail = self._log_tail(session, build)
        summary = summarize_build_failure(tail, buildpacks=method == STRATEGY_BUILDPACKS)
        if header and summary:
            return f"{header}\n{summary}"
        return header or summary or f"Build failed ({build.get('buildStatus', 'unknown status')})"

    def _log_tail(self, session, build: dict) -> str | None:
        log_group, stream = _log_location(build)
        if not log_group or not stream:
            return None
        try:
            response = session.client("logs", config=get_boto3_config()).get_log_events(
                logGroupName=log_group, logStreamName=stream, startFromHead=False, limit=LOG_EVENTS_READ,
            )
        except ClientError as e:
            logger.debug(f"Could not read build log stream {stream}: {_error_code(e)}")
            return None
        messages = [event.get("message", "") for event in response.get("events", [])]
        return "\n".join(messages) if messages else None

    def _delete_source(self, s3, bucket, key, infrastructure) -> None:
        if not bucket or not key:
            return
        try:
            s3.delete_object(Bucket=bucket, Key=key, ExpectedBucketOwner=str(infrastructure.code))
        except ClientError as e:
            logger.warning(f"Could not delete build source {key} (the bucket's lifecycle rule expires it): {_error_code(e)}")

    def log_source(self, application, task_ref: str, config) -> LogSource:
        """CodeBuild reports where it writes each build's log; read that rather than derive it."""
        from api.models.environment import Environment

        infrastructure = application.infrastructure
        environment = Environment.objects.filter(infrastructure_id=infrastructure.id).first()
        if environment is None or not environment.build_project:
            raise BuildError("This infrastructure has no build project")
        session = self._session(infrastructure, config=config)
        build_id = f"{environment.build_project}:{str(task_ref)[len(TASK_PREFIX):]}"
        builds = session.client("codebuild", config=config).batch_get_builds(ids=[build_id]).get("builds") or []
        log_group, stream = _log_location(builds[0]) if builds else (None, None)
        # Until the build reports its stream, use the name AWS gives it: the project's stream
        # prefix ("build", infra/aws/modules/build) and the build id's suffix.
        return LogSource(
            logs_client=session.client("logs", config=config),
            log_group=log_group or environment.build_log_group,
            streams=((LOG_LABEL, stream or f"{DEFAULT_STREAM_PREFIX}/{_suffix_of(build_id)}"),),
        )
