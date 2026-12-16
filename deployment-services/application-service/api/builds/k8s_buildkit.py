"""Image builds inside a Kubernetes cluster the customer brings: a rootless BuildKit Job in the
Launchpad namespace. No cloud builder, no Launchpad-side build.

How one build runs:
1. this side fetches the GitHub source with the user's sealed token, repackages it so the build
   context is the tarball root (api/builds/brokered.context_tarball), and parks it as a BuildContext
   row behind a single-use URL (api/views/build_context.py);
2. a batch/v1 Job in the app namespace: an init container fetches that URL once, then
   `buildctl-daemonless.sh` (moby/buildkit rootless) builds the Dockerfile and pushes the image to
   the customer's registry with the existing `launchpad-registry` pull secret mounted as its
   Docker config (no Secrets API access needed: a pod may mount a Secret of its namespace);
3. the image digest is read from BuildKit's own log line (`pushing manifest for <image>@sha256:...`),
   or from the container's termination message when a cluster lets the builder write it; build logs
   are the Job pod's logs, served by the same build-logs API as every other builder.

Works in both reachability modes, because every Kubernetes call goes through the infrastructure's
target (direct access or the in-cluster agent). Needs `batch/jobs` create in the Role (BYO policy v4).
"""
import json
import logging
import os
import re
import tempfile
import time

from aws.github_source import fetch_source_tarball
from django.conf import settings
from kubernetes import client as k8s
from kubernetes.client.rest import ApiException

from api.builds.brokered import context_tarball
from api.builds.port import (
    BuildBackend,
    BuildError,
    BuildHandle,
    BuildResult,
    LogSource,
    summarize_build_failure,
)
from api.k8s.deployer import connect_target
from api.k8s.targets import ClusterTarget

logger = logging.getLogger(__name__)

BACKEND_ID = "in_cluster_buildkit"
TASK_PREFIX = "k8s-build:"
JOB_PREFIX = "lp-build-"
FETCH_CONTAINER, BUILD_CONTAINER = "fetch", "build"
POLL_SECONDS = 5
JOB_TTL_SECONDS = 3600
MAX_LOG_LINES = 2000
DEFAULTS = {
    "BUILDKIT_IMAGE": "moby/buildkit:v0.18.2-rootless",
    "BUILD_FETCH_IMAGE": "busybox:1.37.0",
}
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_PUSHED_DIGEST = re.compile(r"pushing manifest for \S+@(sha256:[0-9a-f]{64})")


def _setting(name):
    return getattr(settings, name, None) or DEFAULTS[name]


def context_public_url(token: str) -> str:
    base = (getattr(settings, "BUILD_CONTEXT_PUBLIC_URL", "") or f"{settings.PUBLIC_GATEWAY_URL}/api").rstrip("/")
    # Trailing slash: the service route has one, and the fetcher must not depend on a redirect.
    return f"{base}/builds/context/{token}/"


def job_name(build_id: str) -> str:
    return f"{JOB_PREFIX}{build_id}"


def registry_is_insecure(infrastructure) -> bool:
    identity = getattr(infrastructure, "provider_identity", None) or {}
    return str(identity.get("registry_insecure") or "").lower() in ("1", "true", "yes")


def job_manifest(*, name: str, namespace: str, infra_id: str, build_id: str, context_url: str, destination: str,
                 dockerfile: str, insecure_registry: bool, pull_secret: str | None, timeout: int) -> k8s.V1Job:
    labels = {
        "app.kubernetes.io/name": "launchpad-build", "app.kubernetes.io/managed-by": "launchpad",
        "launchpad.dev/managed": "true", "launchpad.dev/infra": infra_id, "launchpad.dev/build-id": build_id,
    }
    output = f"type=image,name={destination},push=true" + (",registry.insecure=true" if insecure_registry else "")
    fetch = k8s.V1Container(
        name=FETCH_CONTAINER, image=_setting("BUILD_FETCH_IMAGE"),
        command=["sh", "-ec", (
            'wget -q -O /workspace/context.tar.gz "$CONTEXT_URL" && mkdir -p /workspace/ctx '
            "&& tar -xzf /workspace/context.tar.gz -C /workspace/ctx && rm /workspace/context.tar.gz "
            '&& echo "context fetched: $(find /workspace/ctx -type f | wc -l) files"'
        )],
        env=[k8s.V1EnvVar(name="CONTEXT_URL", value=context_url)],
        volume_mounts=[k8s.V1VolumeMount(name="workspace", mount_path="/workspace")],
        security_context=_container_security(),
    )
    build = k8s.V1Container(
        name=BUILD_CONTAINER, image=_setting("BUILDKIT_IMAGE"),
        command=["buildctl-daemonless.sh"],
        args=[
            "build", "--frontend", "dockerfile.v0", "--local", "context=/workspace/ctx",
            "--local", "dockerfile=/workspace/ctx", "--opt", f"filename={dockerfile}",
            "--output", output, "--metadata-file", "/workspace/metadata.json", "--progress", "plain",
        ],
        env=[
            k8s.V1EnvVar(name="BUILDKITD_FLAGS", value="--oci-worker-no-process-sandbox"),
            k8s.V1EnvVar(name="DOCKER_CONFIG", value="/home/user/.docker"),
        ],
        volume_mounts=[
            k8s.V1VolumeMount(name="workspace", mount_path="/workspace"),
            k8s.V1VolumeMount(name="buildkit", mount_path="/home/user/.local/share/buildkit"),
            *([k8s.V1VolumeMount(name="docker-config", mount_path="/home/user/.docker", read_only=True)] if pull_secret else []),
        ],
        resources=k8s.V1ResourceRequirements(requests={"cpu": "250m", "memory": "512Mi"},
                                             limits={"cpu": "2", "memory": "4Gi"}),
        # Rootless BuildKit maps a user namespace through the setuid newuidmap/newgidmap helpers,
        # which need the default capability bounding set and privilege escalation left allowed
        # (both within Pod Security "baseline"). Dropping ALL here breaks it ("operation not permitted").
        security_context=k8s.V1SecurityContext(run_as_non_root=True, run_as_user=1000, run_as_group=1000),
    )
    volumes = [
        k8s.V1Volume(name="workspace", empty_dir=k8s.V1EmptyDirVolumeSource()),
        k8s.V1Volume(name="buildkit", empty_dir=k8s.V1EmptyDirVolumeSource()),
    ]
    if pull_secret:
        volumes.append(k8s.V1Volume(name="docker-config", secret=k8s.V1SecretVolumeSource(
            secret_name=pull_secret, items=[k8s.V1KeyToPath(key=".dockerconfigjson", path="config.json")])))
    pod = k8s.V1PodSpec(
        restart_policy="Never", automount_service_account_token=False,
        # The builder images may live in the customer's own registry (a mirror); pull them like app images.
        image_pull_secrets=[k8s.V1LocalObjectReference(name=pull_secret)] if pull_secret else None,
        security_context=k8s.V1PodSecurityContext(run_as_non_root=True, run_as_user=1000, run_as_group=1000,
                                                  fs_group=1000),
        init_containers=[fetch], containers=[build], volumes=volumes,
    )
    return k8s.V1Job(
        metadata=k8s.V1ObjectMeta(name=name, labels=labels),
        spec=k8s.V1JobSpec(
            backoff_limit=0, ttl_seconds_after_finished=JOB_TTL_SECONDS, active_deadline_seconds=timeout,
            template=k8s.V1PodTemplateSpec(metadata=k8s.V1ObjectMeta(labels=labels), spec=pod),
        ),
    )


def _container_security() -> k8s.V1SecurityContext:
    # Rootless BuildKit needs user namespaces; the default (unset) seccomp profile allows them on
    # most clusters. Pod Security "baseline" forbids an explicit Unconfined, so none is set.
    return k8s.V1SecurityContext(allow_privilege_escalation=False, run_as_non_root=True,
                                 capabilities=k8s.V1Capabilities(drop=["ALL"]))


class PodLogs:
    """A CloudWatch-Logs-shaped reader over the Job pod's containers (streams = container names), so
    the build-logs API reads these builds like any other: the token is the number of lines returned."""

    class exceptions:  # mirrors boto3 client.exceptions
        class ResourceNotFoundException(Exception):
            pass

    def __init__(self, target: ClusterTarget, namespace: str, job: str):
        self.target, self.namespace, self.job = target, namespace, job

    def _pod_name(self, apis):
        pods = apis.core.list_namespaced_pod(self.namespace, label_selector=f"job-name={self.job}").items
        if not pods:
            raise self.exceptions.ResourceNotFoundException()
        return max(pods, key=lambda p: p.metadata.creation_timestamp or 0).metadata.name

    def lines(self, container: str) -> list:
        try:
            with connect_target(self.target) as apis:
                raw = apis.core.read_namespaced_pod_log(
                    self._pod_name(apis), self.namespace, container=container, timestamps=True,
                    tail_lines=MAX_LOG_LINES, _request_timeout=(2, 20),
                )
        except ApiException as e:
            if e.status in (400, 404):  # container not started yet, or pod gone
                return []
            raise self.exceptions.ResourceNotFoundException() from None
        events = []
        for line in (raw or "").splitlines():
            stamp, _, message = line.partition(" ")
            events.append({"timestamp": _epoch_ms(stamp), "message": message or line})
        return events

    def get_log_events(self, logGroupName, logStreamName, startFromHead=True, limit=100, nextToken=None):
        offset = int(nextToken.split(":", 1)[1]) if nextToken and nextToken.startswith("o:") else 0
        events = self.lines(logStreamName)[offset:offset + limit]
        return {"events": events, "nextForwardToken": f"o:{offset + len(events)}"}


def digest_from_log_lines(lines) -> str | None:
    found = None
    for line in lines:
        match = _PUSHED_DIGEST.search(line)
        if match:
            found = match.group(1)
    return found


def _epoch_ms(stamp: str) -> int:
    from datetime import datetime

    try:
        return int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


class InClusterBuildKitBuilder(BuildBackend):
    id = BACKEND_ID
    task_prefix = TASK_PREFIX
    needs_build_outputs = False

    def _target(self, infrastructure, environment):
        return ClusterTarget.for_infrastructure(None, infrastructure, environment)

    def start(self, application, infrastructure, environment, build) -> BuildHandle:
        from api.builds.port import build_timeout_seconds
        from api.models.build_context import BuildContext

        target = self._target(infrastructure, environment)
        namespace = target.namespace_for(build.repository_name)
        with tempfile.TemporaryDirectory(prefix="lp-build-") as tmp:
            source = os.path.join(tmp, "source.tar.gz")
            fetch_source_tarball(application, build.sha, source)
            context = os.path.join(tmp, "context.tar.gz")
            dockerfile = context_tarball(source, context, build.build_context, build.dockerfile_path)
            with open(context, "rb") as handle:
                try:
                    row, token = BuildContext.store(application, build.build_id, handle.read())
                except ValueError as e:
                    raise BuildError(str(e)) from None
        name = job_name(build.build_id)
        manifest = job_manifest(
            name=name, namespace=namespace, infra_id=str(infrastructure.id), build_id=build.build_id,
            context_url=context_public_url(token), destination=build.destination, dockerfile=dockerfile,
            insecure_registry=registry_is_insecure(infrastructure),
            pull_secret=(target.image_pull_secrets or [None])[0] if (infrastructure.provider_identity or {}).get("registry") else None,
            timeout=build_timeout_seconds(),
        )
        try:
            with connect_target(target) as apis:
                apis.batch.create_namespaced_job(namespace, manifest)
        except ApiException as e:
            row.delete()
            if e.status == 403:
                raise BuildError("The Launchpad Role in your cluster cannot create build Jobs: run the Refresh Role "
                                 "command from the dashboard (policy v4 adds batch/jobs)") from None
            raise BuildError(f"Could not start the in-cluster build (HTTP {e.status})") from None
        logger.info("Started in-cluster build", extra={
            "infra_id": str(infrastructure.id), "app_id": str(application.id), "build_id": build.build_id,
        })
        return BuildHandle(
            build_id=build.build_id, task_ref=f"{TASK_PREFIX}{name}", infrastructure=infrastructure,
            application_id=str(application.id), repository_name=build.repository_name, image_tag=build.image_tag,
            sha=build.sha, destination=build.destination, is_mock=False,
            state={"job": name, "namespace": namespace, "environment_id": str(environment.id)},
        )

    def wait(self, handle: BuildHandle, timeout: int, *, sleep=time.sleep, clock=time.monotonic) -> BuildResult:
        from api.models.environment import Environment

        environment = Environment.objects.filter(infrastructure_id=handle.infrastructure.id).first()
        target = self._target(handle.infrastructure, environment)
        namespace, name = handle.state["namespace"], handle.state["job"]
        deadline = clock() + timeout
        while True:
            with connect_target(target) as apis:
                try:
                    job = apis.batch.read_namespaced_job(name, namespace)
                except ApiException as e:
                    raise BuildError(f"The build Job disappeared (HTTP {e.status})") from None
                status = job.status
                if status and (status.succeeded or 0) >= 1:
                    return BuildResult(image_tag=handle.image_tag, resolved_sha=handle.sha,
                                       image_digest=self._digest(apis, namespace, name, target))
                if status and (status.failed or 0) >= 1:
                    raise BuildError(self._failure(target, namespace, name))
            if clock() >= deadline:
                try:
                    with connect_target(target) as apis:
                        apis.batch.delete_namespaced_job(name, namespace, propagation_policy="Background")
                except ApiException:
                    logger.warning("Could not delete a timed-out build Job", extra={"job": name})
                raise BuildError(f"Image build did not finish within {timeout} seconds and was cancelled")
            sleep(POLL_SECONDS)

    def _digest(self, apis, namespace: str, name: str, target=None) -> str | None:
        """The pushed image's digest: from the termination message when the builder could write
        one, else from BuildKit's "pushing manifest for <image>@sha256:..." log line."""
        for pod in apis.core.list_namespaced_pod(namespace, label_selector=f"job-name={name}").items:
            for container in pod.status.container_statuses or []:
                terminated = container.state.terminated if container.state else None
                message = (terminated.message if terminated else "") or ""
                try:
                    digest = json.loads(message).get("containerimage.digest")
                except ValueError:
                    digest = None
                match = _DIGEST.search(digest or message)
                if match:
                    return match.group(0)
        return digest_from_log_lines(line["message"] for line in self._lines(target, namespace, name)) if target else None

    @staticmethod
    def _lines(target, namespace, name) -> list:
        try:
            return PodLogs(target, namespace, name).lines(BUILD_CONTAINER)
        except PodLogs.exceptions.ResourceNotFoundException:
            return []

    def _failure(self, target, namespace: str, name: str) -> str:
        logs = PodLogs(target, namespace, name)
        try:
            lines = logs.lines(BUILD_CONTAINER) or logs.lines(FETCH_CONTAINER)
        except PodLogs.exceptions.ResourceNotFoundException:
            lines = []
        summary = summarize_build_failure("\n".join(line["message"] for line in lines[-40:]))
        return f"Image build failed: {summary or 'see the build logs'}"

    def log_source(self, application, task_ref: str, config) -> LogSource:
        from api.models.environment import Environment

        name = task_ref[len(TASK_PREFIX):]
        infrastructure = application.infrastructure
        environment = Environment.objects.filter(infrastructure_id=infrastructure.id).first()
        target = self._target(infrastructure, environment)
        namespace = target.namespace_for(name)
        return LogSource(logs_client=PodLogs(target, namespace, name), log_group=BACKEND_ID,
                         streams=((FETCH_CONTAINER, FETCH_CONTAINER), (BUILD_CONTAINER, BUILD_CONTAINER)))
