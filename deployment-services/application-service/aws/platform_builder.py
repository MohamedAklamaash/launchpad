"""Legacy builder: Kaniko on Launchpad's own Fargate cluster, pushing with a minted per-build
registry credential. Off unless LEGACY_PLATFORM_BUILDER_ENABLED; in-account builders
(aws/codebuild_builder.py) replace it, and it needs platform AWS credentials that a default
production host no longer has."""
import json
import logging
import os
import tempfile
import time

import boto3
from api.builds.port import (
    BUILD_UNAVAILABLE_MESSAGE,
    BuildBackend,
    BuildError,
    BuildHandle,
    BuildLogsUnavailable,
    BuildResult,
    LogSource,
    context_and_dockerfile,
    summarize_build_failure,
    tarball_top_dir,
)
from api.common.envs.application import app_config, require_platform_builder_configured
from api.sources.fetch import fetch_source_tarball
from botocore.config import Config
from botocore.exceptions import ClientError
from shared.mode import PlatformAwsNotConfigured

from aws.ecr import ECRClient
from aws.github_source import (
    docker_config_object_key,
    source_bucket,
    source_object_key,
    upload_source_for_build,
)
from aws.platform_builder_credentials import mint_push_credential
from aws.registry_push import push_credential_for
from aws.session import get_boto3_config

logger = logging.getLogger(__name__)

KANIKO_CONTAINER_NAME = "kaniko"
INIT_CONTAINER_NAME = "init"
LOG_STREAM_PREFIX = "build"

POLL_INTERVAL_SECONDS = 10
LAUNCHER_SESSION_DURATION_SECONDS = 3600


def _env(name: str, *, required: bool = True, default: str = "") -> str:
    value = os.environ.get(name, default).strip()
    if required and not value:
        logger.error("Platform builder misconfigured: %s is not configured", name)
        raise BuildError(BUILD_UNAVAILABLE_MESSAGE)
    return value


def _launcher_role_arn() -> str:
    return _env("PLATFORM_BUILDER_LAUNCHER_ROLE_ARN")


def _cluster() -> str:
    return _env("PLATFORM_BUILDER_CLUSTER")


def _task_definition() -> str:
    return _env("PLATFORM_BUILDER_TASK_DEFINITION")


def _subnet_ids() -> list[str]:
    raw = os.environ.get("PLATFORM_BUILDER_SUBNET_IDS", "")
    subnets = [s.strip() for s in raw.split(",") if s.strip()]
    if not subnets:
        logger.error("Platform builder misconfigured: PLATFORM_BUILDER_SUBNET_IDS is not configured")
        raise BuildError(BUILD_UNAVAILABLE_MESSAGE)
    return subnets


def _security_group_id() -> str:
    return _env("PLATFORM_BUILDER_SECURITY_GROUP_ID")


def _log_group() -> str:
    return _env("PLATFORM_BUILDER_LOG_GROUP")


def _region() -> str:
    return _env("PLATFORM_BUILDER_AWS_REGION", required=False, default="us-east-1") or "us-east-1"


def _launcher_session(*, duration_seconds: int = LAUNCHER_SESSION_DURATION_SECONDS,
                       sts_config: Config | None = None, policy: str | None = None):
    require_platform_builder_configured()
    sts_client = boto3.client(
        "sts",
        aws_access_key_id=app_config.aws_access_key_id,
        aws_secret_access_key=app_config.aws_secret_access_key,
        config=sts_config or Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2}),
    )
    kwargs = {
        "RoleArn": _launcher_role_arn(),
        "RoleSessionName": "launchpad-builder-launcher"[:64],
        "DurationSeconds": duration_seconds,
    }
    if policy:
        kwargs["Policy"] = policy
    response = sts_client.assume_role(**kwargs)
    creds = response["Credentials"]
    return boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
        region_name=_region(),
    )


READ_SESSION_DURATION_SECONDS = 900


def _build_log_group_arn() -> str:
    account_id = _launcher_role_arn().split(":")[4]
    return f"arn:aws:logs:{_region()}:{account_id}:log-group:{_log_group()}"


def _read_only_logs_policy() -> str:
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": "logs:GetLogEvents",
            "Resource": f"{_build_log_group_arn()}:log-stream:*",
        }],
    })


def launcher_session_for_read(*, config: Config | None = None):
    return _launcher_session(
        duration_seconds=READ_SESSION_DURATION_SECONDS, sts_config=config,
        policy=_read_only_logs_policy(),
    )


def task_id_from_arn(task_arn: str) -> str:
    return task_arn.rsplit("/", 1)[-1]


def build_log_group() -> str:
    return _log_group()


def _kaniko_context_and_dockerfile(top_dir: str, build_context: str | None, dockerfile_path: str | None) -> tuple[str, str]:
    return context_and_dockerfile(top_dir, build_context, dockerfile_path)


def _run_build_task(session, *, bucket: str, source_key: str, docker_config_key: str,
                     context_sub_path: str, dockerfile_arg: str, destination: str) -> str:
    ecs = session.client("ecs", config=get_boto3_config())
    response = ecs.run_task(
        cluster=_cluster(),
        taskDefinition=_task_definition(),
        launchType="FARGATE",
        count=1,
        networkConfiguration={
            "awsvpcConfiguration": {
                "subnets": _subnet_ids(),
                "securityGroups": [_security_group_id()],
                "assignPublicIp": "DISABLED",
            }
        },
        overrides={
            "containerOverrides": [
                {
                    "name": INIT_CONTAINER_NAME,
                    "command": ["s3", "cp", f"s3://{bucket}/{docker_config_key}", "/kaniko/.docker/config.json"],
                },
                {
                    "name": KANIKO_CONTAINER_NAME,
                    "command": [
                        "--context", f"s3://{bucket}/{source_key}",
                        "--context-sub-path", context_sub_path,
                        "--dockerfile", dockerfile_arg,
                        "--destination", destination,
                        "--digest-file", "/tmp/image-digest",
                    ],
                },
            ]
        },
    )
    failures = response.get("failures") or []
    tasks = response.get("tasks") or []
    if failures or not tasks:
        reason = "; ".join(f"{f.get('arn', '?')}: {f.get('reason', 'unknown')}" for f in failures) or "no task returned"
        raise BuildError(f"Failed to launch build task: {reason}")
    return tasks[0]["taskArn"]


def _cleanup_source_objects(session, bucket: str | None, source_key: str | None, docker_config_key: str | None) -> None:
    if not bucket:
        return
    s3 = session.client("s3", config=get_boto3_config())
    for key in (source_key, docker_config_key):
        if not key:
            continue
        try:
            s3.delete_object(Bucket=bucket, Key=key)
        except ClientError as e:
            logger.warning(f"Could not delete build source object {key}: {e}")


def _lookup_pushed_digest(handle: BuildHandle) -> str | None:
    try:
        from aws.session import create_boto3_session

        session = create_boto3_session(handle.infrastructure)
        return ECRClient(session).get_image_digest(handle.repository_name, handle.image_tag)
    except Exception as e:
        logger.warning(f"Could not resolve pushed image digest for build {handle.build_id}: {e}")
        return None


def _poll_until_stopped(ecs, handle: BuildHandle, timeout: int) -> dict:
    cluster, task_arn = handle.state["cluster"], handle.state["task_arn"]
    start = time.time()
    while True:
        response = ecs.describe_tasks(cluster=cluster, tasks=[task_arn])
        failures = response.get("failures") or []
        tasks = response.get("tasks") or []
        if not tasks:
            reason = failures[0].get("reason", "unknown") if failures else "unknown"
            raise BuildError(f"Build task for build {handle.build_id} not found: {reason}")

        task = tasks[0]
        if task.get("lastStatus") == "STOPPED":
            return task

        if time.time() - start > timeout:
            try:
                ecs.stop_task(cluster=cluster, task=task_arn, reason="Launchpad build timeout")
            except ClientError as e:
                logger.warning(f"Could not stop timed-out build task {handle.build_id}: {e}")
            raise BuildError(f"Build {handle.build_id} timed out after {timeout} seconds")

        time.sleep(POLL_INTERVAL_SECONDS)


def _tail_build_logs(session, handle: BuildHandle, container_name: str) -> str | None:
    task_arn = handle.state.get("task_arn")
    if not task_arn:
        return None
    stream_name = f"{LOG_STREAM_PREFIX}/{container_name}/{task_id_from_arn(task_arn)}"

    logs_client = session.client("logs", config=get_boto3_config())
    try:
        response = logs_client.get_log_events(
            logGroupName=_log_group(), logStreamName=stream_name, startFromHead=False, limit=200,
        )
    except ClientError as e:
        logger.debug(f"Could not fetch build logs for stream {stream_name}: {e}")
        return None

    messages = [event["message"] for event in response.get("events", [])]
    return "\n".join(messages) if messages else None


def get_build_error(handle: BuildHandle, *, task: dict | None = None, session=None) -> str | None:
    session = session or _launcher_session()

    if task is None:
        ecs = session.client("ecs", config=get_boto3_config())
        try:
            response = ecs.describe_tasks(cluster=handle.state.get("cluster"), tasks=[handle.state.get("task_arn")])
            tasks = response.get("tasks") or []
            task = tasks[0] if tasks else None
        except ClientError as e:
            logger.warning(f"Could not describe build task {handle.build_id}: {e}")
            task = None

    containers = {c.get("name"): c for c in (task or {}).get("containers", [])}
    failing_container = KANIKO_CONTAINER_NAME
    for name, info in containers.items():
        if info.get("exitCode") not in (0, None):
            failing_container = name
            break

    summary = summarize_build_failure(_tail_build_logs(session, handle, failing_container))
    if summary:
        return summary

    stopped_reason = (task or {}).get("stoppedReason")
    if stopped_reason:
        return f"Build failed: {stopped_reason}"
    return f"Build {handle.build_id} failed with no further detail available"


class PlatformKanikoBuilder(BuildBackend):
    id = "platform_kaniko"
    task_prefix = ""

    def start(self, application, infrastructure, environment, build) -> BuildHandle:
        session = _launcher_session()
        bucket = source_bucket()
        source_key: str | None = None
        docker_config_key: str | None = None

        with tempfile.TemporaryDirectory(prefix="lp-build-") as tmp_dir:
            tarball_path = os.path.join(tmp_dir, "source.tar.gz")
            try:
                fetch_source_tarball(application, build.sha, tarball_path)
                top_dir = tarball_top_dir(tarball_path)

                source_key = source_object_key(build.build_id)
                upload_source_for_build(
                    tarball_path, build.build_id, s3_client=session.client("s3", config=get_boto3_config()),
                )

                credential = push_credential_for(
                    infrastructure, environment, build.repository_name, native=mint_push_credential,
                )
                docker_config_key = docker_config_object_key(build.build_id)
                session.client("s3", config=get_boto3_config()).put_object(
                    Bucket=bucket,
                    Key=docker_config_key,
                    Body=json.dumps(credential.docker_config_json()).encode("utf-8"),
                    ServerSideEncryption="AES256",
                    ContentType="application/json",
                )

                context_sub_path, dockerfile_arg = context_and_dockerfile(
                    top_dir, build.build_context, build.dockerfile_path,
                )
                task_arn = _run_build_task(
                    session,
                    bucket=bucket,
                    source_key=source_key,
                    docker_config_key=docker_config_key,
                    context_sub_path=context_sub_path,
                    dockerfile_arg=dockerfile_arg,
                    destination=build.destination,
                )
            except Exception:
                _cleanup_source_objects(session, bucket, source_key, docker_config_key)
                raise

        logger.info(
            "Started legacy platform build",
            extra={"infra_id": str(infrastructure.id), "app_id": str(application.id), "build_id": build.build_id},
        )
        return BuildHandle(
            build_id=build.build_id,
            task_ref=task_id_from_arn(task_arn),
            infrastructure=infrastructure,
            application_id=str(application.id),
            repository_name=build.repository_name,
            image_tag=build.image_tag,
            sha=build.sha,
            destination=build.destination,
            is_mock=False,
            state={
                "cluster": _cluster(),
                "task_arn": task_arn,
                "bucket": bucket,
                "source_key": source_key,
                "docker_config_key": docker_config_key,
            },
        )

    def wait(self, handle: BuildHandle, timeout: int) -> BuildResult:
        session = _launcher_session()
        ecs = session.client("ecs", config=get_boto3_config())
        try:
            task = _poll_until_stopped(ecs, handle, timeout)
            containers = {c.get("name"): c for c in task.get("containers", [])}
            kaniko = containers.get(KANIKO_CONTAINER_NAME) or {}
            if kaniko.get("exitCode") == 0:
                return BuildResult(
                    image_tag=handle.image_tag,
                    resolved_sha=handle.sha,
                    image_digest=_lookup_pushed_digest(handle),
                )
            raise BuildError(get_build_error(handle, task=task, session=session) or f"Build {handle.build_id} failed")
        finally:
            _cleanup_source_objects(
                session, handle.state.get("bucket"), handle.state.get("source_key"),
                handle.state.get("docker_config_key"),
            )

    def log_source(self, application, task_ref: str, config) -> LogSource:
        try:
            session = launcher_session_for_read(config=config)
        except (BuildError, PlatformAwsNotConfigured):
            raise BuildLogsUnavailable(
                "This build ran on Launchpad's former platform builder, whose logs are no longer available"
            ) from None
        return LogSource(
            logs_client=session.client("logs", config=config),
            log_group=build_log_group(),
            streams=tuple(
                (container, f"{LOG_STREAM_PREFIX}/{container}/{task_ref}")
                for container in (INIT_CONTAINER_NAME, KANIKO_CONTAINER_NAME)
            ),
        )
