"""Real-cluster lane, application-service half of bring-your-own Kubernetes.

Skipped unless deploy/k8s-kind/run-kind-lane.sh produced LAUNCHPAD_BYO_ACCESS: the brokered
access infrastructure-service minted from the token create_k8s_service_account.sh issued on kind
(see the infrastructure-service half). infrastructure-service's broker is a localhost stub that
answers with exactly that access. With nothing but the scripted namespace-scoped Role, the real
byo_k8s target deploys v1, rolls out v2, rolls back to v1 (each checked over HTTP through
ingress-nginx), reads logs, sleeps and wakes the app through the real runtime object the services
dispatch to, reads metrics (metrics-server, or the reason it is absent), and deletes the app; the
namespace itself stays, and the token cannot touch anything outside it.
"""
import json
import os
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ACCESS = os.environ.get("LAUNCHPAD_BYO_ACCESS", "")
INGRESS_URL = os.environ.get("LAUNCHPAD_KIND_INGRESS_URL", "http://127.0.0.1:18480")
# Pushed to the lane's authenticated registry; the cluster can pull it only with the scripted pull secret.
IMAGE = os.environ.get("LAUNCHPAD_BYO_IMAGE", "")
# For the in-cluster build: where pods reach this process, and the sample app to build.
HOST_IP = os.environ.get("LAUNCHPAD_AGENT_HOST_IP", "")
SAMPLE_APP = os.environ.get("LAUNCHPAD_KIND_SAMPLE_APP", "")
INTERNAL_TOKEN = "kind-lane-internal-token"

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (ACCESS and IMAGE), reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


class _ThroughTheIngress(urllib.request.HTTPRedirectHandler):
    """The lane has no DNS for the base domain (the script ran with LAUNCHPAD_BASE_DOMAIN=lane.test):
    when an app in host mode redirects to http://<slug>.lane.test/..., follow it through the ingress
    address with the Host header, as a browser with that DNS record would reach it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if not parts.hostname or not parts.hostname.endswith(".lane.test"):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        target = f"{INGRESS_URL}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")
        return urllib.request.Request(target, headers={"Host": parts.hostname})


_opener = urllib.request.build_opener(_ThroughTheIngress())


def _get(path: str, want: str, timeout: float = 180.0, host: str | None = None) -> str:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            request = urllib.request.Request(f"{INGRESS_URL}{path}", headers={"Host": host} if host else {})
            with _opener.open(request, timeout=5) as response:
                body = response.read().decode()
                if want in body:
                    return body
                last = f"{response.status}: {body[:200]}"
        except Exception as exc:
            last = repr(exc)
        time.sleep(2)
    raise AssertionError(f"GET {path} never returned {want!r}; last: {last}")


@pytest.fixture
def lane():
    with open(ACCESS) as source:
        return json.load(source)


def target_apis(infra, environment):
    from api.k8s.targets import ClusterTarget

    target = ClusterTarget.for_infrastructure(None, infra, environment)
    return target.connect(target.prepare())


@pytest.fixture
def broker(lane, settings):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            if self.headers.get("X-INTERNAL-TOKEN") != INTERNAL_TOKEN:
                self.send_response(401)
                self.end_headers()
                return
            body = json.dumps({**lane["access"], "expires_at": int(time.time()) + 3600}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.INFRASTRUCTURE_SERVICE_URL = f"http://127.0.0.1:{server.server_port}"
    settings.INTERNAL_AUTH_TOKEN = INTERNAL_TOKEN
    yield calls
    server.shutdown()


@pytest.fixture
def byo_app(schema_db, settings, monkeypatch, lane, broker):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.EKS_HOST_MODE_ENABLED = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    monkeypatch.setattr("api.runtimes.registry.is_dev_mode", lambda mode: False)
    monkeypatch.delenv("LAUNCHPAD_K8S_TARGET", raising=False)
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    user = User.objects.create(id=uuid.uuid4(), email=f"kind-{uuid.uuid4()}@x.io", user_name="kind")
    infra = Infrastructure.objects.create(
        user=user, name="kind-byo", cloud_provider="byo", compute_type="byo_k8s", max_cpu=4.0, max_memory=8.0,
        is_mock=False, code="kind-lane", is_cloud_authenticated=True, provider_identity=lane["identity"],
    )
    environment = Environment.objects.create(
        infrastructure=infra, status="ACTIVE", cluster_arn=lane["identity"]["server"],
    )
    app = Application.objects.create(
        user=user, infrastructure=infra, name=f"byo-{uuid.uuid4().hex[:6]}",
        project_remote_url="https://github.com/o/r", project_branch="main", project_commit_hash="a" * 16,
        port=8080, alloted_cpu=0.25, alloted_memory=0.25, envs={"GREETING": "hello-from-your-cluster"},
    )
    yield app, environment, infra
    from api.k8s.deployer import delete_runtime_resources

    try:
        app.refresh_from_db()
    except Application.DoesNotExist:
        return  # the nuke test already removed it, cluster objects included
    if app.runtime_refs:
        delete_runtime_resources(None, infra, environment, app.runtime_refs)


def test_deploy_rollout_rollback_logs_delete_with_only_the_scripted_role(byo_app, broker, lane):
    from kubernetes.client.rest import ApiException

    from api.k8s.deployer import K8sDeployer
    from api.k8s.targets import ClusterTarget
    from api.services.application_cleanup_service import ApplicationCleanupService
    from api.services.runtime_logs_service import RuntimeLogsService

    app, environment, infra = byo_app
    slug, namespace = app.name, lane["identity"]["namespace"]

    refs = K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v1", [])
    assert refs["namespace"] == namespace and refs["namespace_owned"] is False
    assert "version=v1" in _get(f"/{slug}/", "version=v1")
    assert "greeting=hello-from-your-cluster" in _get(f"/{slug}/", "greeting=")
    assert refs.get("public_address"), "public address resolved from Ingress.status.loadBalancer"
    # The script was run with LAUNCHPAD_BASE_DOMAIN=lane.test: the app also answers at its own host.
    assert refs.get("public_url") == f"http://{slug}.lane.test/", refs
    assert "version=v1" in _get("/", "version=v1", host=f"{slug}.lane.test")
    assert broker and all(call.startswith("/api/v1/internal/infrastructures/cluster-access/") for call in broker)

    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v2", [])
    _get(f"/{slug}/", "version=v2")
    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v1", [])
    _get(f"/{slug}/", "version=v1")

    app.refresh_from_db()
    from datetime import UTC, datetime, timedelta

    from api.runtimes.registry import real_runtime_for

    runtime = real_runtime_for(infra)
    assert runtime is not None, "a real, opted-in BYO infrastructure dispatches to the Kubernetes runtime"
    logs = runtime.logs(app, container="app", minutes=10)
    assert any("served /" in e["message"] for e in logs.events), logs.events[:5]
    assert isinstance(RuntimeLogsService(), RuntimeLogsService)

    end = datetime.now(UTC)
    metrics = runtime.metrics(app, time_range="1h", start=end - timedelta(hours=1), end=end, period=60)
    # kind has no metrics-server, and RBAC answers before the aggregated API would 404: until the
    # policy grants metrics.k8s.io reads, the honest answer is "the Role lacks the grant".
    assert metrics.series["cpu_percent"] or metrics.unavailable.get("cpu_percent") in (
        "metrics_server_not_installed", "role_missing_metrics_grant")

    app.status = "ACTIVE"
    app.save(update_fields=["status"])
    runtime.sleep(app)
    app.refresh_from_db()
    assert app.status == "SLEEPING" and app.is_sleeping and app.desired_count == 1
    with target_apis(infra, environment) as apis:
        for _ in range(60):
            if not apis.core.list_namespaced_pod(namespace, label_selector=f"app={slug}").items:
                break
            time.sleep(2)
        assert not apis.core.list_namespaced_pod(namespace, label_selector=f"app={slug}").items, "pods gone after sleep"
    runtime.wake(app)
    app.refresh_from_db()
    assert app.status == "ACTIVE" and not app.is_sleeping
    _get(f"/{slug}/", "version=v1")

    target = ClusterTarget.for_infrastructure(None, infra, environment)
    with target.connect(target.prepare()) as apis:
        assert apis.custom is not None
        # The lane ran create_k8s_service_account.sh --discovery, so cluster-wide *reads* of nodes
        # and namespaces are allowed (the launchpad-discovery ClusterRole); everything else outside
        # the namespace, and every Secret, ConfigMap or pod read elsewhere, stays forbidden.
        assert apis.core.list_node().items, "--discovery lets the token list nodes, read only"
        assert any(ns.metadata.name == "kube-system" for ns in apis.core.list_namespace().items)
        for forbidden in (
            lambda: apis.core.list_namespaced_secret(namespace),
            lambda: apis.core.list_namespaced_secret("kube-system"),
            lambda: apis.core.list_namespaced_config_map("kube-system"),
            lambda: apis.core.list_namespaced_pod("kube-system"),
            lambda: apis.apps.delete_namespaced_deployment("coredns", "kube-system"),
            lambda: apis.core.delete_node("lp-mc-k8s-control-plane"),
        ):
            with pytest.raises(ApiException) as caught:
                forbidden()
            assert caught.value.status == 403

    ApplicationCleanupService().cleanup_application(app)
    with target.connect(target.prepare()) as apis:
        for read in (lambda: apis.apps.read_namespaced_deployment(slug, namespace),
                     lambda: apis.core.read_namespaced_service(slug, namespace),
                     lambda: apis.networking.read_namespaced_ingress(slug, namespace),
                     lambda: apis.networking.read_namespaced_network_policy(f"{slug}-allow-serving", namespace)):
            with pytest.raises(ApiException) as caught:
                read()
            assert caught.value.status == 404
        assert apis.networking.read_namespaced_network_policy("default-deny-ingress", namespace)


def test_infrastructure_nuke_removes_a_deployed_app_from_the_cluster(byo_app, broker, lane, monkeypatch):
    """The code behind POST /internal/applications/nuke/, which the teardown orchestrator's `apps`
    step calls: a really deployed app is removed from the cluster and its record deleted."""
    from kubernetes.client.rest import ApiException

    from api.k8s.deployer import K8sDeployer
    from api.k8s.targets import ClusterTarget
    from api.models.application import Application
    from api.services.application_service import ApplicationService

    published = []
    monkeypatch.setattr("api.services.application_service.ApplicationEventProducer.publish_application_deleted",
                        lambda app_id: published.append(app_id))
    app, environment, infra = byo_app
    slug, namespace = app.name, lane["identity"]["namespace"]
    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v1", [])
    _get(f"/{slug}/", "version=v1")

    result = ApplicationService().nuke_applications_for_infrastructure(str(infra.id))
    assert result["errors"] == [] and result["deleted_count"] == 1, result
    assert published == [str(app.id)]
    assert not Application.objects.filter(id=app.id).exists()

    target = ClusterTarget.for_infrastructure(None, infra, environment)
    with target.connect(target.prepare()) as apis:
        for read in (lambda: apis.apps.read_namespaced_deployment(slug, namespace),
                     lambda: apis.core.read_namespaced_service(slug, namespace),
                     lambda: apis.networking.read_namespaced_ingress(slug, namespace),
                     lambda: apis.core.read_namespaced_config_map(f"{slug}-nginx", namespace)):
            with pytest.raises(ApiException) as caught:
                read()
            assert caught.value.status == 404
@pytest.mark.skipif(not (HOST_IP and SAMPLE_APP), reason="needs the lane's host address and sample app")
def test_in_cluster_build_pushes_to_the_registry_and_the_image_deploys(byo_app, lane, settings, monkeypatch):
    """A rootless BuildKit Job in the app namespace builds the sample app from a context it fetched
    from this process over a single-use URL, pushes to the lane's registry with the scripted pull
    secret as its credential, reports the digest, and the pushed image then rolls out."""
    import tarfile

    from pytest_django.live_server_helper import LiveServer

    from api.builds.registry import start_build, wait_for_build
    from api.k8s.deployer import K8sDeployer
    from api.models.build_context import BuildContext

    app, environment, infra = byo_app
    environment.ecr_repository_url = IMAGE
    environment.save(update_fields=["ecr_repository_url"])
    assert infra.provider_identity.get("registry_insecure") is True, "the lane registry is plain HTTP"

    def sample_source(application, sha, dest):
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(SAMPLE_APP, arcname=f"repo-{sha[:7]}", filter=lambda t: None if "__pycache__" in t.name else t)

    monkeypatch.setattr("api.builds.k8s_buildkit.fetch_source_tarball", sample_source)
    # The lane pre-loads the builder images into kind under its own tags (no pulls from inside the cluster).
    for name in ("BUILDKIT_IMAGE", "BUILD_FETCH_IMAGE"):
        if os.environ.get(name):
            setattr(settings, name, os.environ[name])
    settings.ALLOWED_HOSTS = ["*"]
    settings.STATIC_URL = settings.STATIC_URL or "/static/"
    settings.ROOT_URLCONF = "api.tests.lane_urls"
    server = LiveServer("0.0.0.0:0")
    # Request threads are daemon threads that stop() never joins; a context fetch still being served
    # at teardown would then race the flush of the shared in-memory connection.
    server.thread.httpd.daemon_threads = False
    try:
        port = server.url.rsplit(":", 1)[-1]
        settings.BUILD_CONTEXT_PUBLIC_URL = f"http://{HOST_IP}:{port}/api/v1"
        handle = start_build(app, infra, "b" * 40)
        assert BuildContext.objects.filter(build_id=handle.build_id).exists()
        result = wait_for_build(handle, timeout=600)
        assert result.image_digest and result.image_digest.startswith("sha256:")
        assert not BuildContext.objects.filter(build_id=handle.build_id).exists(), "the context was fetched once and is gone"
    finally:
        server.stop()

    slug = app.name
    K8sDeployer(None, app, environment).deploy(f"{IMAGE}@{result.image_digest}", [])
    _get(f"/{slug}/", "version=")
