"""Real-cluster lane, application-service half of bring-your-own Kubernetes in AGENT mode.

Skipped unless deploy/k8s-kind/run-kind-lane.sh produced LAUNCHPAD_BYO_AGENT_READY: the relay URL of
the live infrastructure-service the other half is serving, and the agent-mode infrastructure it
onboarded. This process has no cluster address, CA or token, and LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS
is unset, so it could not dial the kind API server if it tried. The real byo_k8s target (access
"agent") runs K8sDeployer, logs, sleep, wake and delete through the relay and the agent pod:
deploy v1, roll out v2, roll back to v1, each checked over HTTP through ingress-nginx.
"""
import json
import os
import time
import urllib.request
import uuid

import pytest

READY = os.environ.get("LAUNCHPAD_BYO_AGENT_READY", "")
INGRESS_URL = os.environ.get("LAUNCHPAD_KIND_INGRESS_URL", "http://127.0.0.1:18480")
IMAGE = os.environ.get("LAUNCHPAD_BYO_IMAGE", "")

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (READY and IMAGE), reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


def _get(path: str, want: str, timeout: float = 240.0) -> str:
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
def ready():
    with open(READY) as source:
        return json.load(source)


@pytest.fixture
def agent_app(schema_db, settings, monkeypatch, ready):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.EKS_HOST_MODE_ENABLED = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    settings.INFRASTRUCTURE_SERVICE_URL = ready["relay_url"]
    settings.INTERNAL_AUTH_TOKEN = ready["internal_token"]
    monkeypatch.setattr("api.runtimes.registry.is_dev_mode", lambda mode: False)
    monkeypatch.delenv("LAUNCHPAD_K8S_TARGET", raising=False)
    monkeypatch.delenv("LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS", raising=False)
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    user = User.objects.create(id=uuid.uuid4(), email=f"kind-{uuid.uuid4()}@x.io", user_name="kind")
    infra = Infrastructure.objects.create(
        id=uuid.UUID(ready["infra_id"]), user=user, name="kind-byo-agent", cloud_provider="byo",
        compute_type="byo_k8s", max_cpu=4.0, max_memory=8.0, is_mock=False, code="kind-agent",
        is_cloud_authenticated=True, provider_identity=ready["identity"],
    )
    environment = Environment.objects.create(
        infrastructure=infra, status="ACTIVE", cluster_arn=ready["identity"]["server"],
    )
    app = Application.objects.create(
        user=user, infrastructure=infra, name=f"agent-{uuid.uuid4().hex[:6]}",
        project_remote_url="https://github.com/o/r", project_branch="main", project_commit_hash="a" * 16,
        port=8080, alloted_cpu=0.25, alloted_memory=0.25, envs={"GREETING": "hello-through-the-agent"},
    )
    yield app, environment, infra
    from api.k8s.deployer import delete_runtime_resources

    app.refresh_from_db()
    if app.runtime_refs:
        delete_runtime_resources(None, infra, environment, app.runtime_refs)


def test_deploy_rollout_rollback_logs_sleep_wake_delete_through_the_agent(agent_app, ready):
    from kubernetes.client.rest import ApiException

    from api.k8s.agent_relay_client import AgentRelayError
    from api.k8s.deployer import K8sDeployer
    from api.k8s.targets import AgentAccess, ClusterTarget
    from api.runtimes.registry import real_runtime_for
    from api.services.application_cleanup_service import ApplicationCleanupService

    app, environment, infra = agent_app
    slug, namespace = app.name, ready["namespace"]
    target = ClusterTarget.for_infrastructure(None, infra, environment)
    assert isinstance(target.access, AgentAccess)

    refs = K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v1", [])
    assert refs["namespace"] == namespace and refs["namespace_owned"] is False
    _get(f"/{slug}/", "version=v1")
    _get(f"/{slug}/", "greeting=hello-through-the-agent")
    assert refs.get("public_address"), "public address read from Ingress.status through the agent"

    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v2", [])
    _get(f"/{slug}/", "version=v2")
    K8sDeployer(None, app, environment).deploy(f"{IMAGE}:byo-v1", [])
    _get(f"/{slug}/", "version=v1")

    runtime = real_runtime_for(infra)
    app.refresh_from_db()
    logs = runtime.logs(app, container="app", minutes=10)
    assert any("served /" in e["message"] for e in logs.events), logs.events[:5]

    app.status = "ACTIVE"
    app.save(update_fields=["status"])
    runtime.sleep(app)
    app.refresh_from_db()
    assert app.status == "SLEEPING"
    with target.connect(target.prepare()) as apis:
        for _ in range(60):
            if not apis.core.list_namespaced_pod(namespace, label_selector=f"app={slug}").items:
                break
            time.sleep(2)
        assert not apis.core.list_namespaced_pod(namespace, label_selector=f"app={slug}").items
    runtime.wake(app)
    _get(f"/{slug}/", "version=v1")

    # The lane onboarded this cluster with --discovery, so the agent forwards the discovery
    # ClusterRole's cluster-wide reads (namespaces, nodes) and nothing more: other namespaces' pods,
    # Secrets and any cluster-wide write are refused before the API server sees them. The
    # direct-mode half proves the Role itself refuses them too.
    with target.connect(target.prepare()) as apis:
        names = [ns.metadata.name for ns in apis.core.list_namespace().items]
        assert namespace in names and "kube-system" in names
        for forbidden in (lambda: apis.core.list_namespaced_pod("kube-system"),
                          lambda: apis.core.read_namespaced_secret("launchpad-agent-token", namespace),
                          lambda: apis.core.delete_namespace("kube-public"),
                          lambda: apis.apps.delete_namespaced_deployment("coredns", "kube-system")):
            with pytest.raises(AgentRelayError, match="refused a command"):
                forbidden()

    ApplicationCleanupService().cleanup_application(app)
    with target.connect(target.prepare()) as apis:
        for read in (lambda: apis.apps.read_namespaced_deployment(slug, namespace),
                     lambda: apis.core.read_namespaced_service(slug, namespace),
                     lambda: apis.networking.read_namespaced_ingress(slug, namespace)):
            with pytest.raises(ApiException) as caught:
                read()
            assert caught.value.status == 404
