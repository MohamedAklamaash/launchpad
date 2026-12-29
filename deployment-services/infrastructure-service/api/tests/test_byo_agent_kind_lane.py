"""Real-cluster lane, infrastructure-service half of bring-your-own Kubernetes in AGENT mode.

Skipped unless deploy/k8s-kind/run-kind-lane.sh set LAUNCHPAD_BYO_AGENT_LANE. The Launchpad side
here is forbidden to dial the cluster: LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS is unset, so the kind
API server (a loopback address) would be refused by the SSRF guard, and the identity records the
in-cluster address. Everything reaches the cluster through the real agent pod:

1. this process serves the real infrastructure-service HTTP API on a port the kind pods can reach;
2. app_scripts/create_k8s_service_account.sh --agent onboards against it and installs the agent
   Deployment from the callback reply (the agent image was built and loaded into kind by the lane);
3. the real provisioner waits for the agent's first poll, then probes the Role through it;
4. the relay URL and the infrastructure id go to LAUNCHPAD_BYO_AGENT_READY_OUT for the
   application-service half, which deploys through this server's agent relay; this test keeps
   serving until LAUNCHPAD_BYO_AGENT_DONE appears;
5. revocation: forget the agent; its next poll is 401, the pod exits, the transport answers 401.
"""
import base64
import json
import os
import subprocess
import time
import uuid
from unittest.mock import MagicMock

import pytest

LANE = os.environ.get("LAUNCHPAD_BYO_AGENT_LANE", "")
READY_OUT = os.environ.get("LAUNCHPAD_BYO_AGENT_READY_OUT", "")
DONE = os.environ.get("LAUNCHPAD_BYO_AGENT_DONE", "")
KUBECONFIG = os.environ.get("LAUNCHPAD_KIND_KUBECONFIG", "")
HOST_IP = os.environ.get("LAUNCHPAD_AGENT_HOST_IP", "")
AGENT_IMAGE = os.environ.get("LAUNCHPAD_AGENT_IMAGE", "")
NAMESPACE = os.environ.get("LAUNCHPAD_BYO_AGENT_NAMESPACE", "lp-agent")
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
DONE_WAIT_SECONDS = int(os.environ.get("LAUNCHPAD_BYO_AGENT_DONE_WAIT", "1500"))

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(not (LANE and READY_OUT and DONE and KUBECONFIG and HOST_IP and AGENT_IMAGE),
                       reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


@pytest.fixture
def lane(monkeypatch, settings):
    # The real module stays importable (api/routes.py imports its queue names when the live server
    # resolves its first URL); only the enqueue is stubbed, since no worker runs here.
    monkeypatch.setattr("api.services.infra_queue.InfraQueue.enqueue_provision", staticmethod(lambda *a, **k: True))
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    for real_mode in ("api.services.terraform_worker.is_dev_mode", "api.views.aws_availability.is_dev_mode",
                      "shared.k8s.client.is_dev_mode"):
        monkeypatch.setattr(real_mode, lambda mode: False)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv("LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS", raising=False)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    settings.BYO_AGENT_IMAGE = AGENT_IMAGE
    settings.BYO_AGENT_POLL_WAIT_SECONDS = 5
    settings.BYO_AGENT_CONNECT_WAIT_SECONDS = 240
    settings.ALLOWED_HOSTS = ["*"]
    yield


@pytest.fixture
def server(settings, transactional_db):
    from pytest_django.live_server_helper import LiveServer

    # Django's live server wraps the app in a static-files handler that needs STATIC_URL to be a string.
    settings.STATIC_URL = settings.STATIC_URL or "/static/"
    settings.ROOT_URLCONF = "api.tests.lane_urls"
    # Depends on the test database so it is torn down BEFORE the flush: the agent pod keeps polling
    # until the namespace is gone, and a poll served from the server thread during the flush breaks
    # the shared in-memory connection ("DatabaseWrapper objects created in a thread ...").
    live = LiveServer("0.0.0.0:0")
    finish_requests_before_stopping(live)
    yield live
    live.stop()


def finish_requests_before_stopping(live) -> None:
    """Make live.stop() wait for the requests still being served. Django's ThreadedWSGIServer runs
    each request on a daemon thread, which socketserver neither tracks nor joins, so stop() returned
    while an agent long-poll (up to BYO_AGENT_POLL_WAIT_SECONDS) was still on the shared in-memory
    connection, and the flush that followed failed the lane at teardown. Non-daemon threads are
    joined by server_close(). The agent sends Connection: close, so no handler outlives its request."""
    live.thread.httpd.daemon_threads = False


def _kubectl(*args) -> str:
    return subprocess.run(["kubectl", "--kubeconfig", KUBECONFIG, *args], check=True, capture_output=True,
                          text=True, timeout=120).stdout


@pytest.mark.timeout(DONE_WAIT_SECONDS + 600)
def test_agent_mode_connects_a_cluster_launchpad_never_dials(lane, server):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.agent import AgentTransport
    from api.models.cluster_agent import ClusterAgent
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.terraform_worker import TerraformWorker
    from django.conf import settings

    port = server.url.rsplit(":", 1)[-1]
    local = f"http://127.0.0.1:{port}/api/v1"
    for_pods = f"http://{HOST_IP}:{port}/api/v1"

    user = User.objects.create(id=uuid.uuid4(), email=f"kind-{uuid.uuid4()}@x.io", user_name="kind")
    infra = Infrastructure.objects.create(
        user=user, name="kind-byo-agent", cloud_provider="byo", compute_type="byo_k8s",
        code="kind-agent", organization_id=uuid.uuid4(),
    )
    Environment.objects.create(infrastructure=infra, status="PENDING")
    onboarding_token = infra.issue_onboarding_token()

    env = {
        **os.environ, "KUBECONFIG": KUBECONFIG, "LAUNCHPAD_INFRA_ID": str(infra.id),
        "LAUNCHPAD_ONBOARDING_TOKEN": onboarding_token, "LAUNCHPAD_CLUSTER_ID": "kind-agent",
        "LAUNCHPAD_NAMESPACE": NAMESPACE, "LAUNCHPAD_CALLBACK_URL": f"{local}/infrastructures/onboarding/callback/",
        "LAUNCHPAD_AGENT_URL": for_pods, "LAUNCHPAD_AGENT_IMAGE": AGENT_IMAGE,
        # --discovery: the agent may also forward the ClusterRole's cluster-wide reads (nodes, namespaces).
        "LAUNCHPAD_DISCOVERY": "1",
    }
    for key in ("LAUNCHPAD_REGISTRY", "LAUNCHPAD_REGISTRY_USERNAME", "LAUNCHPAD_REGISTRY_PASSWORD"):
        if os.environ.get(f"LAUNCHPAD_BYO_AGENT_{key[10:]}"):
            env[key] = os.environ[f"LAUNCHPAD_BYO_AGENT_{key[10:]}"]
    script = subprocess.run(["bash", f"{REPO}/app_scripts/create_k8s_service_account.sh", "--agent"], env=env, check=False,
                            capture_output=True, text=True, timeout=300)
    assert script.returncode == 0, script.stdout + script.stderr
    assert "lpa_" not in script.stdout + script.stderr, "the agent token never reaches the terminal"

    infra.refresh_from_db()
    assert infra.provider_identity["connect_mode"] == "agent"
    assert infra.provider_identity["agent_token_hash"] and infra.provider_credential.startswith("enc:v1:")
    assert not Environment.objects.get(infrastructure=infra).cluster_arn

    # The provisioner waits for the agent's first poll (the pod is starting now), then checks the Role through it.
    TerraformWorker.provision(str(infra.id))
    environment = Environment.objects.get(infrastructure=infra)
    assert environment.status == "ACTIVE", environment.error_message
    assert "Connected to Kubernetes v1." in environment.logs
    seen = ClusterAgent.objects.get(infrastructure=infra)
    assert seen.last_seen_at is not None and seen.namespace == NAMESPACE and seen.agent_version

    # Same transport the probe used: a call the Role allows, and one the agent refuses before the API server sees it.
    with AgentTransport(infra, timeout=60) as transport:
        status, version = transport.request("GET", "/version")
        assert status == 200 and version["gitVersion"].startswith("v1.")
        status, pods = transport.request("GET", f"/api/v1/namespaces/{NAMESPACE}/pods",
                                         {"labelSelector": "app.kubernetes.io/name=launchpad-agent"})
        assert status == 200 and len(pods["items"]) == 1
        with pytest.raises(ProvisioningUnavailable, match="refused a command"):
            transport.request("GET", "/api/v1/namespaces/kube-system/secrets")
        with pytest.raises(ProvisioningUnavailable, match="refused a command"):
            transport.request("DELETE", f"/api/v1/namespaces/{NAMESPACE}")

    # Discovery (lp-disc-providers' port) over the agent: the namespace inventory and, since the
    # script granted the discovery ClusterRole, the cluster-wide section too; nothing else widened.
    from api.cloud_providers import discovery as d
    from api.cloud_providers.registry import adapter_for

    assert infra.provider_identity.get("discovery_scope") == "cluster"
    inventory = adapter_for("byo").discovery_port().discover(infra, {}, d.DiscoveryScope(regions=(), timeout_seconds=180))
    cluster_section = inventory.section(d.KUBERNETES)
    assert cluster_section is not None and not cluster_section.denied, cluster_section
    assert all(a.status == d.ACCESS_OK for a in cluster_section.access), [(a.actions, a.status, a.message) for a in cluster_section.access]
    cluster_row = next(item for item in cluster_section.items if item.kind == "k8s:cluster")
    assert cluster_row.counts.get("nodes", 0) >= 1, cluster_row.counts
    assert any(item.kind == "k8s:namespace" and item.name == NAMESPACE for item in cluster_section.items)
    workloads = inventory.section(d.CONTAINERS)
    assert workloads is not None and not workloads.denied, workloads
    assert any(item.name == "launchpad-agent" for item in workloads.items), [i.name for i in workloads.items]

    with open(READY_OUT, "w") as out:
        json.dump({"relay_url": f"http://127.0.0.1:{port}", "infra_id": str(infra.id),
                   "identity": infra.provider_identity, "internal_token": settings.INTERNAL_AUTH_TOKEN,
                   "namespace": NAMESPACE}, out)
    os.chmod(READY_OUT, 0o600)

    deadline = time.monotonic() + DONE_WAIT_SECONDS
    while not os.path.exists(DONE):
        assert time.monotonic() < deadline, "the application-service half did not finish in time"
        time.sleep(1)

    # Teardown through the agent (ByoTeardown over AgentTransport): empty the namespace, then revoke.
    # Deleting the ServiceAccount through the agent garbage-collects the agent with it (its
    # Deployment, ConfigMap and Secret are owned by that account); revoke_access also forgets the
    # agent's token, so the transport answers 401: the proof for a cluster Launchpad cannot dial.
    from api.cloud_providers.teardown import Retryable, TeardownContext

    port = adapter_for("byo").teardown(infra)
    emitted = []
    ctx = TeardownContext(infra=infra, emit=emitted.append)
    inventory = {r.id: r for r in port.inventory(ctx)}
    assert inventory == {r.id: r for r in port.inventory(ctx)}, "inventory must not change anything"
    assert not any("launchpad-agent" in rid for rid in inventory), "the agent is access, removed only by revoke"
    deadline = time.monotonic() + 240
    while True:
        try:
            port.destroy(ctx)
            break
        except Retryable:
            assert time.monotonic() < deadline, "destroy through the agent did not finish"
            time.sleep(3)
    report = port.verify(ctx)
    assert report.ok, report.to_dict()

    results = port.revoke_access(ctx)
    assert [(r.kind, r.status) for r in results] == [("byo:serviceaccount", "deleted"), ("byo:agent-token", "deleted")]
    infra.refresh_from_db()
    assert "agent_token_hash" not in infra.provider_identity
    assert AgentTransport(infra, timeout=5).request("GET", "/version") == (401, {})
    revoked = port.verify_access_revoked(ctx)
    assert "HTTP 401" in revoked.checked_scopes[0]
    expected = {"byo:namespace", "byo:retained-volumes", "byo:clusterrolebinding"}
    assert {r.kind for r in revoked.leftovers} == expected, revoked.to_dict()

    gone = False
    for _ in range(60):
        left = _kubectl("-n", NAMESPACE, "get", "deployment,configmap,secret,serviceaccount,role,rolebinding",
                        "-l", "launchpad.dev/managed=true", "-o", "name").split()
        left += [o for o in _kubectl("-n", NAMESPACE, "get", "deployment,serviceaccount", "-o", "name").split()
                 if o.endswith(("/launchpad-agent", "/launchpad-deployer"))]
        if not left:
            gone = True
            break
        time.sleep(3)
    assert gone, f"the agent and Launchpad's access objects outlived the ServiceAccount: {left}"
