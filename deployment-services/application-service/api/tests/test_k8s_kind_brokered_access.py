"""Real-cluster lane for the GKE/AKS access path: BrokeredAccess against a live kind API server.

infrastructure-service's broker is replaced by a localhost HTTP stub that answers exactly what
the real one returns (endpoint, ca_data, bearer, expires_at), using a kind ServiceAccount token
that deploy/k8s-kind/run-kind-lane.sh mints. Proves the application-service half end to end:
the internal call and its token header, CA pinning, bearer auth, and a write. It does not prove
Azure/Google issue that bearer (no account), and it stops at connect: kind has no GKE/AKS
ingress class, so a full rollout would fail for a reason unrelated to access.
"""
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

SERVER = os.environ.get("LAUNCHPAD_KIND_SERVER", "")
CA = os.environ.get("LAUNCHPAD_KIND_CA", "")
BEARER = os.environ.get("LAUNCHPAD_KIND_BEARER", "")
INTERNAL_TOKEN = "kind-lane-internal-token"

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (SERVER and CA and BEARER), reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


@pytest.fixture
def broker():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            calls.append((url.path, parse_qs(url.query), self.headers.get("X-INTERNAL-TOKEN")))
            if self.headers.get("X-INTERNAL-TOKEN") != INTERNAL_TOKEN:
                self.send_response(401)
                self.end_headers()
                return
            body = json.dumps({"endpoint": SERVER, "ca_data": CA, "token": BEARER,
                               "expires_at": int(time.time()) + 3600}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", calls
    server.shutdown()


@pytest.mark.parametrize("compute_type,provider", [("aks", "azure"), ("gke_autopilot", "gcp")])
def test_brokered_access_reaches_a_real_api_server(broker, settings, monkeypatch, compute_type, provider):
    from kubernetes import client as k8s

    from api.k8s.deployer import connect_target
    from api.k8s.targets import ClusterTarget
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    url, calls = broker
    settings.INFRASTRUCTURE_SERVICE_URL = url
    settings.INTERNAL_AUTH_TOKEN = INTERNAL_TOKEN
    monkeypatch.delenv("LAUNCHPAD_K8S_TARGET", raising=False)
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    user = User.objects.create(id=uuid.uuid4(), email=f"kind-{uuid.uuid4()}@x.io", user_name="kind")
    infra = Infrastructure.objects.create(
        user=user, name="kind-brokered", cloud_provider=provider, compute_type=compute_type,
        max_cpu=4.0, max_memory=8.0, is_mock=False, code="kind", is_cloud_authenticated=True,
    )
    environment = Environment.objects.create(infrastructure=infra, status="ACTIVE", cluster_arn="clusters/kind")

    target = ClusterTarget.for_infrastructure(None, infra, environment)
    assert target.access.__class__.__name__ == "BrokeredAccess"
    name = f"lp-brokered-{uuid.uuid4().hex[:8]}"
    with connect_target(target) as apis:
        namespaces = {ns.metadata.name for ns in apis.core.list_namespace().items}
        assert "kube-system" in namespaces
        apis.core.create_namespaced_config_map("default", k8s.V1ConfigMap(metadata=k8s.V1ObjectMeta(name=name)))
        apis.core.delete_namespaced_config_map(name, "default")

    assert calls and calls[0][0] == "/api/v1/internal/infrastructures/cluster-access/"
    assert calls[0][1] == {"infrastructure_id": [str(infra.id)]}
    assert calls[0][2] == INTERNAL_TOKEN
