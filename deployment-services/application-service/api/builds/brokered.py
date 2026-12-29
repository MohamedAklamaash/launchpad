"""In-account image builds that infrastructure-service brokers: Cloud Build (GCP) and ACR Tasks (Azure).

One class for every such provider. Each step is an allowlisted build operation
(`build_upload`, `build_start`, `build_status`, `build_logs`, `build_cancel` in the provider's
runtime_operations.json), so this side never holds a cloud credential and never builds a provider
request. The upload target it receives is good for one object only: a token downscoped to creating
that object (GCP), or a SAS URL for one blob (Azure). Mock-verified only: never run against a real
Google Cloud project or Azure subscription.
"""
import logging
import math
import os
import tarfile
import tempfile
import time

import requests
from aws.github_source import fetch_source_tarball

from api.builds.buildpacks import missing_dockerfile_note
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
from api.runtimes import broker

logger = logging.getLogger(__name__)

POLL_SECONDS = 10
UPLOAD_TIMEOUT = (5, 600)
LOG_LINES = 1000


def context_tarball(source_path, dest_path, build_context, dockerfile_path) -> str:
    """Repackages a GitHub source tarball so the build context is its root, which is what both Cloud
    Build (`docker build .`) and ACR Tasks (the source location is the context) expect. Returns the
    Dockerfile path relative to that root. Links and anything that would leave the context are dropped."""
    top_dir = tarball_top_dir(source_path)
    context_dir, dockerfile = context_and_dockerfile(top_dir, build_context, dockerfile_path)
    prefix = f"{context_dir}/"
    found = False
    with tarfile.open(source_path, "r:gz") as src, tarfile.open(dest_path, "w:gz") as dst:
        for member in src.getmembers():
            if not member.name.startswith(prefix) or not (member.isfile() or member.isdir()):
                continue
            relative = member.name[len(prefix):]
            if not relative or relative.startswith("/") or ".." in relative.split("/"):
                continue
            member.name = relative
            found = found or relative == dockerfile
            dst.addfile(member, src.extractfile(member) if member.isfile() else None)
    if not found:
        raise BuildError(f"{dockerfile} was not found in the build context{missing_dockerfile_note()}")
    return dockerfile


def _upload(target: dict, path) -> None:
    headers = dict(target.get("upload_headers") or {})
    if target.get("upload_bearer"):
        headers["Authorization"] = f"Bearer {target['upload_bearer']}"
    with open(path, "rb") as body:
        try:
            response = requests.request(target.get("upload_method") or "PUT", target["upload_url"], data=body,
                                        headers=headers, timeout=UPLOAD_TIMEOUT)
        except requests.RequestException as e:
            raise BuildError(f"Uploading the build source failed: {type(e).__name__}") from None
    if response.status_code not in (200, 201):
        raise BuildError(f"Uploading the build source failed (HTTP {response.status_code})")


def _image_name(destination: str) -> str:
    """The image reference without its registry host (ACR Tasks names images inside its own registry)."""
    return destination.split("/", 1)[1] if "/" in destination else destination


def _operation(infrastructure_id, name, params) -> dict:
    try:
        return broker.run_operation(infrastructure_id, name, params)
    except broker.RuntimeBrokerError as e:
        raise BuildError(str(e)) from None


class BrokeredLogs:
    """A CloudWatch-Logs-shaped reader over the build_logs operation, so the build-logs API reads these
    builds like any other: the forward token is the number of lines already returned."""

    class exceptions:  # mirrors boto3 client.exceptions
        class ResourceNotFoundException(Exception):
            pass

    def __init__(self, infrastructure_id):
        self.infrastructure_id = infrastructure_id

    def _lines(self, build_ref) -> list:
        try:
            result = broker.run_operation(self.infrastructure_id, "build_logs", {"build_ref": build_ref,
                                                                                 "lines": LOG_LINES})
        except broker.RuntimeBrokerError:
            raise self.exceptions.ResourceNotFoundException() from None
        if result.get("log_link"):
            try:
                response = requests.get(result["log_link"], timeout=(2, 20))
            except requests.RequestException:
                return []
            if response.status_code != 200:
                return []
            return [{"timestamp": 0, "message": line} for line in response.text.splitlines()[-LOG_LINES:]]
        return [{"timestamp": 0, "message": str(entry.get("message") or "")} for entry in result.get("entries") or []]

    def get_log_events(self, logGroupName, logStreamName, startFromHead=True, limit=100, nextToken=None):
        offset = int(nextToken.split(":", 1)[1]) if nextToken and nextToken.startswith("o:") else 0
        events = self._lines(logStreamName)[offset:offset + limit]
        return {"events": events, "nextForwardToken": f"o:{offset + len(events)}"}


class BrokeredBuilder(BuildBackend):
    def __init__(self, build_service: str):
        self.id = build_service
        self.task_prefix = f"{build_service}:"

    def start(self, application, infrastructure, environment, build) -> BuildHandle:
        timeout = max(300, min(28800, math.ceil(build_timeout_seconds())))
        with tempfile.TemporaryDirectory(prefix="lp-build-") as tmp:
            source = os.path.join(tmp, "source.tar.gz")
            fetch_source_tarball(application, build.sha, source)
            context = os.path.join(tmp, "context.tar.gz")
            dockerfile = context_tarball(source, context, build.build_context, build.dockerfile_path)
            target = _operation(infrastructure.id, "build_upload", {"build_id": build.build_id})
            if not target.get("upload_url") or not target.get("source"):
                raise BuildError("The build upload target was incomplete")
            _upload(target, context)
        started = _operation(infrastructure.id, "build_start", {
            "source": target["source"], "dockerfile": dockerfile, "image": build.destination,
            "image_name": _image_name(build.destination), "timeout_seconds": timeout,
        })
        build_ref = started.get("build_ref")
        if not build_ref:
            raise BuildError("The build service returned no build id")
        logger.info("Started in-account build", extra={
            "infra_id": str(infrastructure.id), "app_id": str(application.id), "build_id": build.build_id,
        })
        return BuildHandle(
            build_id=build.build_id, task_ref=f"{self.task_prefix}{build_ref}", infrastructure=infrastructure,
            application_id=str(application.id), repository_name=build.repository_name, image_tag=build.image_tag,
            sha=build.sha, destination=build.destination, is_mock=False, state={"build_ref": build_ref},
        )

    def wait(self, handle: BuildHandle, timeout: int, *, sleep=time.sleep, clock=time.monotonic) -> BuildResult:
        infrastructure_id = handle.infrastructure.id
        build_ref = handle.state.get("build_ref") or handle.task_ref[len(self.task_prefix):]
        deadline = clock() + timeout
        while True:
            status = _operation(infrastructure_id, "build_status", {"build_ref": build_ref})
            state = status.get("state")
            if state == "succeeded":
                return BuildResult(image_tag=handle.image_tag, resolved_sha=handle.sha, image_digest=status.get("digest"))
            if state == "failed":
                raise BuildError(self._failure(infrastructure_id, build_ref, status))
            if clock() >= deadline:
                try:
                    broker.run_operation(infrastructure_id, "build_cancel", {"build_ref": build_ref})
                except broker.RuntimeBrokerError:
                    logger.warning("Could not cancel a timed-out build", extra={"build_ref": build_ref})
                raise BuildError(f"Image build did not finish within {timeout} seconds and was cancelled")
            sleep(POLL_SECONDS)

    def _failure(self, infrastructure_id, build_ref, status) -> str:
        try:
            lines = BrokeredLogs(infrastructure_id)._lines(build_ref)
        except BrokeredLogs.exceptions.ResourceNotFoundException:
            lines = []
        summary = summarize_build_failure("\n".join(line["message"] for line in lines[-40:]))
        return f"Image build failed: {summary or status.get('detail') or 'see the build logs'}"

    def log_source(self, application, task_ref: str, config) -> LogSource:
        build_ref = task_ref[len(self.task_prefix):]
        return LogSource(logs_client=BrokeredLogs(application.infrastructure_id), log_group=self.id,
                         streams=(("build", build_ref),))
