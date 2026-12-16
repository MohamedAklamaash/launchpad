"""In-cluster image builds for a cluster the customer brings (api/builds/k8s_buildkit.py): the
registry picks this builder for byo with no provisioned build outputs; a build parks its context
behind a single-use URL and runs a rootless BuildKit Job in the app namespace; the digest comes
from the container's termination message; logs are the pod's; failures are summarized."""
import io
import json
import tarfile
import uuid
from typing import ClassVar
from unittest.mock import MagicMock

import kubernetes.client as k8s_client
import pytest
from django.test import RequestFactory

from api.tests.test_byo_kubernetes_runtime import IDENTITY

pytestmark = pytest.mark.django_db


@pytest.fixture
def byo(schema_db, settings, monkeypatch):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    settings.PUBLIC_GATEWAY_URL = "https://launchpad.example"
    settings.BUILD_CONTEXT_PUBLIC_URL = ""
    monkeypatch.setattr("api.builds.registry.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("shared.k8s.client.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("api.k8s.deployer.is_dev_mode", lambda mode: False)
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.io", user_name="k")
    infra = Infrastructure.objects.create(
        user=user, name="byo", cloud_provider="byo", compute_type="byo_k8s", max_cpu=4.0, max_memory=8.0,
        is_mock=False, code="prod-eu", is_cloud_authenticated=True,
        provider_identity={**IDENTITY, "registry": "registry.acme.example/launchpad", "registry_insecure": True},
    )
    environment = Environment.objects.create(
        infrastructure=infra, status="ACTIVE", cluster_arn=IDENTITY["server"],
        ecr_repository_url="registry.acme.example/launchpad",
    )
    app = Application.objects.create(
        user=user, infrastructure=infra, name="orders", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="a" * 40, port=8080, alloted_cpu=0.25, alloted_memory=0.5,
        dockerfile_path="docker/Dockerfile",
    )
    return app, infra, environment


def _source_tarball(path, top="repo-abc"):
    with tarfile.open(path, "w:gz") as tar:
        for name, body in ((f"{top}/docker/Dockerfile", b"FROM scratch\n"), (f"{top}/app.py", b"print(1)\n")):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))


@pytest.fixture
def cluster(monkeypatch):
    log = []
    created = {}

    class Batch:
        def create_namespaced_job(self, namespace, job):
            created["namespace"], created["job"] = namespace, job
            log.append(("create_job", namespace, job.metadata.name))

        def read_namespaced_job(self, name, namespace):
            log.append(("read_job", namespace, name))
            return created.get("status", k8s_client.V1Job(status=k8s_client.V1JobStatus(active=1)))

        def delete_namespaced_job(self, name, namespace, **kwargs):
            log.append(("delete_job", namespace, name))

    class Core:
        pods: ClassVar[list] = []

        def list_namespaced_pod(self, namespace, label_selector=None, **kwargs):
            log.append(("list_pods", namespace, label_selector))
            return k8s_client.V1PodList(items=self.pods)

        log_text = "2026-12-17T10:00:00Z step 1\n2026-12-17T10:00:01Z step 2\n2026-12-17T10:00:02Z error: boom\n"

        def read_namespaced_pod_log(self, name, namespace, container=None, **kwargs):
            log.append(("logs", namespace, name, container))
            return self.log_text

    class FakeApiClient:
        def __init__(self, configuration):
            pass

        def close(self):
            pass

    core = Core()
    monkeypatch.setattr("kubernetes.client.ApiClient", FakeApiClient)
    monkeypatch.setattr(k8s_client, "CoreV1Api", lambda _c: core)
    monkeypatch.setattr(k8s_client, "AppsV1Api", lambda _c: MagicMock())
    monkeypatch.setattr(k8s_client, "NetworkingV1Api", lambda _c: MagicMock())
    monkeypatch.setattr(k8s_client, "CustomObjectsApi", lambda _c: MagicMock())
    monkeypatch.setattr(k8s_client, "BatchV1Api", lambda _c: Batch())
    monkeypatch.setattr("api.k8s.cluster_access_client.fetch_cluster_access", lambda infra_id: {
        "endpoint": "https://203.0.113.10:6443", "tls_server_name": "k8s.acme.example", "ca_data": "Q0E=",
        "token": "sa-token", "expires_at": 4102444800,
    })
    monkeypatch.setattr("api.builds.k8s_buildkit.fetch_source_tarball", lambda app, sha, dest: _source_tarball(dest))
    monkeypatch.setattr("api.builds.k8s_buildkit.POLL_SECONDS", 0)
    return log, created, core


def test_byo_picks_the_in_cluster_builder_without_provisioned_build_outputs(byo):
    from api.builds.k8s_buildkit import InClusterBuildKitBuilder
    from api.builds.registry import select_backend

    _app, infra, environment = byo
    assert environment.build_project is None
    assert isinstance(select_backend(infra, environment), InClusterBuildKitBuilder)


def test_start_parks_the_context_once_and_runs_a_rootless_buildkit_job(byo, cluster):
    from api.builds.registry import start_build
    from api.models.build_context import BuildContext

    app, infra, _environment = byo
    _log, created, _ = cluster
    handle = start_build(app, infra, "a" * 40)
    assert handle.task_ref.startswith("k8s-build:lp-build-") and handle.state["namespace"] == "launchpad"

    row = BuildContext.objects.get(build_id=handle.build_id)
    assert row.fetched_at is None and row.size_bytes == len(bytes(row.content))
    with tarfile.open(fileobj=io.BytesIO(bytes(row.content)), mode="r:gz") as tar:
        assert sorted(tar.getnames()) == ["app.py", "docker/Dockerfile"], "the build context is the tarball root"

    job = created["job"]
    assert created["namespace"] == "launchpad" and job.metadata.name == f"lp-build-{handle.build_id}"
    assert job.metadata.labels["launchpad.dev/infra"] == str(infra.id) and job.spec.backoff_limit == 0
    pod = job.spec.template.spec
    assert pod.automount_service_account_token is False and pod.security_context.run_as_non_root is True
    fetch, build = pod.init_containers[0], pod.containers[0]
    context_url = fetch.env[0].value
    assert context_url.startswith("https://launchpad.example/api/builds/context/") and context_url.endswith("/")
    assert len(context_url.rstrip("/").rsplit("/", 1)[1]) >= 32
    assert "moby/buildkit" in build.image and "rootless" in build.image
    assert "--opt" in build.args and build.args[build.args.index("--opt") + 1] == "filename=docker/Dockerfile"
    output = build.args[build.args.index("--output") + 1]
    assert output == f"type=image,name={handle.destination},push=true,registry.insecure=true"
    assert "--metadata-file" in build.args
    mounts = {m.name: m.mount_path for m in build.volume_mounts}
    assert mounts["docker-config"] == "/home/user/.docker", "push credential = the pull secret mounted as a file"
    volumes = {v.name: v for v in pod.volumes}
    assert volumes["docker-config"].secret.secret_name == "launchpad-registry"
    assert volumes["docker-config"].secret.items[0].key == ".dockerconfigjson"
    assert build.security_context.seccomp_profile is None, "baseline Pod Security forbids an explicit Unconfined"
    assert build.security_context.capabilities is None and build.security_context.allow_privilege_escalation is None, \
        "rootless BuildKit's setuid newuidmap needs the default bounding set"
    assert fetch.security_context.capabilities.drop == ["ALL"] and fetch.security_context.allow_privilege_escalation is False


def test_wait_reads_the_digest_from_the_termination_message(byo, cluster):
    from api.builds.k8s_buildkit import InClusterBuildKitBuilder
    from api.builds.registry import start_build

    app, infra, _environment = byo
    _log, created, core = cluster
    handle = start_build(app, infra, "a" * 40)
    digest = "sha256:" + "e" * 64
    created["status"] = k8s_client.V1Job(status=k8s_client.V1JobStatus(succeeded=1))
    core.pods = [k8s_client.V1Pod(
        metadata=k8s_client.V1ObjectMeta(name="lp-build-x-abcde"),
        status=k8s_client.V1PodStatus(container_statuses=[k8s_client.V1ContainerStatus(
            name="build", image="x", image_id="x", ready=False, restart_count=0,
            state=k8s_client.V1ContainerState(terminated=k8s_client.V1ContainerStateTerminated(
                exit_code=0, message=json.dumps({"containerimage.digest": digest}))),
        )]),
    )]
    result = InClusterBuildKitBuilder().wait(handle, timeout=60, sleep=lambda s: None)
    assert result.image_digest == digest and result.resolved_sha == "a" * 40 and result.image_tag == handle.image_tag


def test_without_a_termination_message_the_digest_comes_from_the_push_log_line(byo, cluster):
    from api.builds.k8s_buildkit import InClusterBuildKitBuilder, digest_from_log_lines
    from api.builds.registry import start_build

    app, infra, _environment = byo
    _log, created, core = cluster
    handle = start_build(app, infra, "a" * 40)
    digest = "sha256:" + "9" * 64
    created["status"] = k8s_client.V1Job(status=k8s_client.V1JobStatus(succeeded=1))
    core.pods = [k8s_client.V1Pod(metadata=k8s_client.V1ObjectMeta(name="lp-build-x-abcde"),
                                  status=k8s_client.V1PodStatus(container_statuses=[]))]
    core.log_text = (f"2026-12-17T10:00:00Z #8 exporting manifest {digest} done\n"
                     f"2026-12-17T10:00:01Z #8 pushing manifest for registry.acme.example/launchpad:orders-aaa@{digest} done\n")
    result = InClusterBuildKitBuilder().wait(handle, timeout=60, sleep=lambda s: None)
    assert result.image_digest == digest
    assert digest_from_log_lines(["nothing here"]) is None


def test_a_failed_job_is_summarized_from_its_logs_and_a_timeout_deletes_it(byo, cluster):
    from api.builds.k8s_buildkit import InClusterBuildKitBuilder
    from api.builds.port import BuildError
    from api.builds.registry import start_build

    app, infra, _environment = byo
    log, created, core = cluster
    handle = start_build(app, infra, "a" * 40)
    core.pods = [k8s_client.V1Pod(metadata=k8s_client.V1ObjectMeta(name="lp-build-x-abcde"), status=k8s_client.V1PodStatus())]
    created["status"] = k8s_client.V1Job(status=k8s_client.V1JobStatus(failed=1))
    with pytest.raises(BuildError, match=r"(?s)Image build failed: .*error: boom"):
        InClusterBuildKitBuilder().wait(handle, timeout=60, sleep=lambda s: None)

    created["status"] = k8s_client.V1Job(status=k8s_client.V1JobStatus(active=1))
    clock = iter([0, 100, 100, 100])
    with pytest.raises(BuildError, match="did not finish within 60 seconds"):
        InClusterBuildKitBuilder().wait(handle, timeout=60, sleep=lambda s: None, clock=lambda: next(clock))
    assert ("delete_job", "launchpad", handle.state["job"]) in log


def test_build_logs_read_the_pod_by_container_with_offset_tokens(byo, cluster):
    from api.builds.registry import log_source, start_build

    app, infra, _environment = byo
    _log, _created, core = cluster
    handle = start_build(app, infra, "a" * 40)
    core.pods = [k8s_client.V1Pod(metadata=k8s_client.V1ObjectMeta(name="lp-build-x-abcde"), status=k8s_client.V1PodStatus())]
    source = log_source(app, handle.task_ref, None)
    assert [label for label, _ in source.streams] == ["fetch", "build"]
    first = source.logs_client.get_log_events(logGroupName=source.log_group, logStreamName="build", limit=2)
    assert [e["message"] for e in first["events"]] == ["step 1", "step 2"] and first["nextForwardToken"] == "o:2"
    assert first["events"][0]["timestamp"] > 0
    rest = source.logs_client.get_log_events(logGroupName=source.log_group, logStreamName="build", limit=10,
                                             nextToken=first["nextForwardToken"])
    assert [e["message"] for e in rest["events"]] == ["error: boom"]


def test_context_download_is_single_use_and_token_bound(byo):
    from api.models.build_context import BuildContext
    from api.views.build_context import build_context_download

    app, _, _ = byo
    row, token = BuildContext.store(app, "b" * 32, b"\x1f\x8bcontext")
    factory = RequestFactory()
    assert build_context_download(factory.get(f"/api/v1/builds/context/{token}x/"), token + "x").status_code == 404
    assert build_context_download(factory.get("/api/v1/builds/context/x/"), "").status_code == 404
    response = build_context_download(factory.get(f"/api/v1/builds/context/{token}/"), token)
    assert response.status_code == 200 and response.content == b"\x1f\x8bcontext"
    assert response["Content-Type"] == "application/gzip" and response["Cache-Control"] == "no-store"
    assert build_context_download(factory.get(f"/api/v1/builds/context/{token}/"), token).status_code == 404
    assert not BuildContext.objects.filter(id=row.id).exists()


def test_expired_contexts_are_swept_and_oversized_ones_refused(byo, settings):
    from django.utils import timezone

    from api.models.build_context import BuildContext

    app, _, _ = byo
    row, token = BuildContext.store(app, "c" * 32, b"old")
    BuildContext.objects.filter(id=row.id).update(expires_at=timezone.now() - timezone.timedelta(seconds=1))
    assert BuildContext.take(token) is None and not BuildContext.objects.filter(id=row.id).exists()
    with pytest.raises(ValueError, match="limit"):
        BuildContext.store(app, "d" * 32, b"x" * (BuildContext.MAX_BYTES + 1))


def test_context_url_prefers_the_explicit_base(byo, settings):
    from api.builds.k8s_buildkit import context_public_url

    settings.BUILD_CONTEXT_PUBLIC_URL = "http://172.18.0.1:40123/api/v1/"
    assert context_public_url("tok") == "http://172.18.0.1:40123/api/v1/builds/context/tok/"
