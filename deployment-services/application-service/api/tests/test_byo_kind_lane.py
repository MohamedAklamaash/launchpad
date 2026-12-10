"""Real-cluster lane, application-service half of bring-your-own Kubernetes.

Skipped unless deploy/k8s-kind/run-kind-lane.sh produced LAUNCHPAD_BYO_ACCESS: the brokered
access infrastructure-service minted from the token create_k8s_service_account.sh issued on kind
(see the infrastructure-service half). infrastructure-service's broker is a localhost stub that
answers with exactly that access. With nothing but the scripted namespace-scoped Role, the real
byo_k8s target deploys v1, rolls out v2, rolls back to v1 (each checked over HTTP through
ingress-nginx), reads logs through RuntimeLogsService, and deletes the app; the namespace
itself stays, and the token cannot touch anything outside it.
"""
import json
import os
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ACCESS = os.environ.get("LAUNCHPAD_BYO_ACCESS", "")
INGRESS_URL = os.environ.get("LAUNCHPAD_KIND_INGRESS_URL", "http://127.0.0.1:18480")
# Pushed to the lane's authenticated registry; the cluster can pull it only with the scripted pull secret.
IMAGE = os.environ.get("LAUNCHPAD_BYO_IMAGE", "")
INTERNAL_TOKEN = "kind-lane-internal-token"

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (ACCESS and IMAGE), reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


def _get(path: str, want: str, timeout: float = 180.0) -> str:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{INGRESS_URL}{path}", timeout=5) as response:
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

    app.refresh_from_db()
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
    assert broker and all(call.startswith("/api/v1/internal/infrastructures/cluster-access/") for call in broker)

    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v2", [])
    _get(f"/{slug}/", "version=v2")
    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v1", [])
    _get(f"/{slug}/", "version=v1")

    app.refresh_from_db()
    logs = RuntimeLogsService()._tail_eks(None, app, environment, infra, "app", 10, False, time.monotonic() + 30)
    assert any("served /" in e["message"] for e in logs.events), logs.events[:5]

    target = ClusterTarget.for_infrastructure(None, infra, environment)
    with target.connect(target.prepare()) as apis:
        for forbidden in (
            lambda: apis.core.list_namespace(),
            lambda: apis.core.list_namespaced_secret(namespace),
            lambda: apis.core.list_namespaced_pod("kube-system"),
            lambda: apis.apps.delete_namespaced_deployment("coredns", "kube-system"),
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
