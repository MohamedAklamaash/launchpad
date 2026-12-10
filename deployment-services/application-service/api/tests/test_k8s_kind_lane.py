"""Real-cluster lane: the generic Kubernetes deploy path against a live kind cluster.

Skipped unless LAUNCHPAD_KIND_KUBECONFIG points at a cluster prepared by
deploy/k8s-kind/run-kind-lane.sh (kind + ingress-nginx + the two sample images loaded).
Drives the real K8sDeployer through the generic 'kubeconfig' target: deploy v1, roll out v2,
roll back to v1 (each checked over HTTP through the Ingress), read the app's logs through
RuntimeLogsService, then delete every runtime resource.
"""
import os
import time
import urllib.request
import uuid

import pytest

KUBECONFIG = os.environ.get("LAUNCHPAD_KIND_KUBECONFIG", "")
INGRESS_URL = os.environ.get("LAUNCHPAD_KIND_INGRESS_URL", "http://127.0.0.1:18480")
IMAGE = os.environ.get("LAUNCHPAD_KIND_IMAGE", "launchpad-kind-sample")

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not KUBECONFIG, reason="needs LAUNCHPAD_KIND_KUBECONFIG (see deploy/k8s-kind/)"),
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
def kind_app(schema_db, settings, monkeypatch):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.EKS_HOST_MODE_ENABLED = False
    monkeypatch.setenv("LAUNCHPAD_K8S_TARGET", "kubeconfig")
    monkeypatch.setenv("LAUNCHPAD_K8S_KUBECONFIG", KUBECONFIG)
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    user = User.objects.create(id=uuid.uuid4(), email=f"kind-{uuid.uuid4()}@x.io", user_name="kind")
    infra = Infrastructure.objects.create(
        user=user, name="kind", cloud_provider="aws", compute_type="eks", max_cpu=4.0, max_memory=8.0,
        is_mock=False, code="000000000000", is_cloud_authenticated=True,
    )
    environment = Environment.objects.create(
        infrastructure=infra, status="ACTIVE", cluster_arn="arn:aws:eks:local:000000000000:cluster/kind",
    )
    app = Application.objects.create(
        user=user, infrastructure=infra, name=f"kind-{uuid.uuid4().hex[:6]}",
        project_remote_url="https://github.com/o/r", project_branch="main", project_commit_hash="a" * 16,
        port=8080, alloted_cpu=0.25, alloted_memory=0.25, envs={"GREETING": "hello-from-launchpad"},
    )
    yield app, environment, infra
    from api.k8s.deployer import delete_runtime_resources, runtime_refs_for

    app.refresh_from_db()
    delete_runtime_resources(None, infra, environment, app.runtime_refs or runtime_refs_for(app.name, "kubernetes"))


def test_deploy_rollout_rollback_logs_delete_on_a_real_cluster(kind_app):
    from kubernetes import client as k8s
    from kubernetes.client.rest import ApiException

    from api.k8s.deployer import K8sDeployer, delete_runtime_resources, namespace_for
    from api.k8s.targets import ClusterTarget
    from api.services.runtime_logs_service import RuntimeLogsService

    app, environment, infra = kind_app
    slug = app.name

    refs = K8sDeployer(None, app, environment).deploy(f"{IMAGE}:v1", [])
    assert refs["runtime"] == "kubernetes"
    assert "version=v1" in _get(f"/{slug}/", "version=v1")
    assert "greeting=hello-from-launchpad" in _get(f"/{slug}/", "greeting=")
    assert refs.get("public_address"), "public address resolved from Ingress.status.loadBalancer"

    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:v2", [])
    _get(f"/{slug}/", "version=v2")

    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:v1", [])
    _get(f"/{slug}/", "version=v1")

    logs = RuntimeLogsService()._tail_eks(None, app, environment, infra, "app", 10, False, time.monotonic() + 30)
    assert any("served /" in e["message"] for e in logs.events), logs.events[:5]

    app.refresh_from_db()
    delete_runtime_resources(None, infra, environment, app.runtime_refs)
    target = ClusterTarget.for_infrastructure(None, infra, environment)
    with target.connect(target.prepare()) as apis:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                ns = apis.core.read_namespace(namespace_for(slug))
            except ApiException as exc:
                assert exc.status == 404
                break
            assert ns.status.phase == "Terminating"
            time.sleep(2)
        else:
            raise AssertionError("namespace was not deleted")
        assert isinstance(apis.core, k8s.CoreV1Api)
