"""Real-cluster lane, infrastructure-service half of bring-your-own Kubernetes.

Skipped unless deploy/k8s-kind/run-kind-lane.sh ran app_scripts/create_k8s_service_account.sh
against kind and captured its callback body in LAUNCHPAD_BYO_CALLBACK. The captured body goes
through the real onboarding callback view (validation, SSRF guard, sealing), then the real
connection check asks the kind API server, with the scripted token, whether the Role covers
every deploy call. The brokered access this service would hand application-service is written
to LAUNCHPAD_BYO_ACCESS_OUT for the application-service half (test_byo_kind_lane.py there).
"""
import base64
import json
import os
import sys
import types
import uuid
from unittest.mock import MagicMock

import pytest
from rest_framework.test import APIRequestFactory

CALLBACK = os.environ.get("LAUNCHPAD_BYO_CALLBACK", "")
ACCESS_OUT = os.environ.get("LAUNCHPAD_BYO_ACCESS_OUT", "")

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (CALLBACK and ACCESS_OUT), reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


@pytest.fixture
def lane(monkeypatch, settings):
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    for real_mode in ("api.services.terraform_worker.is_dev_mode", "api.views.aws_availability.is_dev_mode",
                      "shared.k8s.client.is_dev_mode"):
        monkeypatch.setattr(real_mode, lambda mode: False)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    yield
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _onboarded():
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.views.infrastructure import infrastructure_onboarding_callback

    with open(CALLBACK) as source:
        payload = json.load(source)
    user = User.objects.create(id=uuid.uuid4(), email=f"kind-{uuid.uuid4()}@x.io", user_name="kind")
    infra = Infrastructure.objects.create(
        user=user, name="kind-byo", cloud_provider="byo", compute_type="byo_k8s", max_cpu=4, max_memory=8,
        code=payload["account_id"], organization_id=uuid.uuid4(),
    )
    Environment.objects.create(infrastructure=infra, status="PENDING")
    payload.update(infra_id=str(infra.id), onboarding_token=infra.issue_onboarding_token())
    response = infrastructure_onboarding_callback(
        APIRequestFactory().post("/api/v1/infrastructures/onboarding/callback/", payload, format="json"))
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    return infra, payload


def test_scripted_access_connects_and_covers_every_deploy_call(lane):
    from api.cloud_providers.byo import policy_data
    from api.models.environment import Environment
    from api.services.terraform_worker import TerraformWorker
    from api.views.infrastructure_internal import (
        infrastructure_cluster_access,
        infrastructure_runtime_operation,
    )

    infra, payload = _onboarded()
    token = payload["credentials"]["token"]
    assert infra.provider_credential.startswith("enc:v1:") and token not in infra.provider_credential
    assert infra.provider_identity["namespace"] == payload["identity"]["namespace"]

    TerraformWorker.provision(str(infra.id))
    environment = Environment.objects.get(infrastructure=infra)
    assert environment.status == "ACTIVE", environment.error_message
    assert "Connected to Kubernetes v1." in environment.logs and token not in environment.logs
    assert environment.cluster_arn == payload["identity"]["server"]

    login = infrastructure_runtime_operation(APIRequestFactory().post(
        "/internal", {"infrastructure_id": str(infra.id), "operation": "registry_login", "params": {}}, format="json"))
    assert login.status_code == 200, login.data
    assert login.data["registry"] == payload["identity"]["registry"].split("/", 1)[0]
    assert login.data["username"] == payload["credentials"]["registry_username"]
    assert login.data["password"] == payload["credentials"]["registry_password"]

    response = infrastructure_cluster_access(
        APIRequestFactory().get("/internal", {"infrastructure_id": str(infra.id)}))
    assert response.status_code == 200, response.data
    assert response.data["token"] == token
    with open(ACCESS_OUT, "w") as out:
        json.dump({"access": dict(response.data), "identity": infra.provider_identity,
                   "rules": policy_data.rules()}, out)
    os.chmod(ACCESS_OUT, 0o600)


def test_the_check_names_a_grant_the_role_lacks(lane, monkeypatch):
    """The SelfSubjectAccessReviews are real: ask for one rule the Role does not have."""
    from api.cloud_providers.byo import cluster, policy_data

    infra, _ = _onboarded()
    extra = {"apiGroups": [""], "resources": ["secrets"], "verbs": ["list"]}
    monkeypatch.setattr(policy_data, "rules", lambda real=policy_data.rules: [*real(), extra])
    version, missing = cluster.probe(infra, policy_data)
    assert version.startswith("v1.")
    assert missing == ["list secrets"]


def test_a_tampered_token_is_rejected_by_the_cluster(lane):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo import cluster, policy_data
    from api.models.infrastructure import Infrastructure
    from api.services.provider_onboarding import seal_provider_credential

    infra, payload = _onboarded()
    forged = payload["credentials"]["token"][:-8] + "AAAAAAAA"
    Infrastructure.objects.filter(id=infra.id).update(provider_credential=seal_provider_credential(
        json.dumps({"token": forged})))
    infra.refresh_from_db()
    with pytest.raises(ProvisioningUnavailable, match="HTTP 401"):
        cluster.probe(infra, policy_data)


def test_a_wrong_ca_fails_tls_verification(lane):
    import datetime

    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo import cluster, policy_data
    from api.models.infrastructure import Infrastructure
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    infra, _ = _onboarded()
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "not-the-cluster-ca")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(7).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    wrong = base64.b64encode(cert.public_bytes(serialization.Encoding.PEM)).decode()
    Infrastructure.objects.filter(id=infra.id).update(provider_identity={**infra.provider_identity, "ca_data": wrong})
    infra.refresh_from_db()
    with pytest.raises(ProvisioningUnavailable, match="did not verify"):
        cluster.probe(infra, policy_data)


class _LaneTransport:
    """The direct dial the discovery port uses in production (byo/transport.py); until that module
    is on main the lane builds the same thing from the pinned, TLS-verified client."""

    def __init__(self, infra):
        self.infra = infra

    def request(self, method, path, params=None, body=None):
        from api.cloud_providers.byo import cluster
        from api.common.envs.application import app_config
        from kubernetes.client.rest import ApiException
        from shared.k8s.client import k8s_api_client

        reached = cluster.access(self.infra)
        with k8s_api_client(self.infra, app_config.mode, endpoint=reached["endpoint"], ca_data=reached["ca_data"],
                            token=reached["token"], tls_server_name=reached["tls_server_name"]) as api:
            query = sorted((str(k), str(v)) for k, v in (params or {}).items())
            headers = {"Accept": "application/json", "Authorization": f"Bearer {reached['token']}"}
            try:
                response = api.rest_client.request(method, reached["endpoint"] + path, query_params=query,
                                                   headers=headers, _preload_content=True)
            except ApiException as e:
                return e.status, json.loads(e.body or "{}")
            return response.status, json.loads(response.data or b"{}")


def test_discovery_reads_the_namespace_and_the_cluster_with_the_scripted_grants(lane):
    """The real token against kind: with the --discovery ClusterRole the inventory lists nodes,
    namespaces and the lane's own objects, read only, and nothing secret-looking comes back."""
    from api.cloud_providers import discovery as d
    from api.cloud_providers.byo import discovery as byo
    from api.cloud_providers.registry import adapter_for

    infra, payload = _onboarded()
    assert payload["identity"]["discovery"] is True, "the lane re-ran the script with --discovery"
    port = byo.ByoDiscovery(adapter_for("byo"), reader_factory=lambda i, scope: byo.ClusterReader(_LaneTransport(i), scope))
    inventory = port.discover(infra, {}, d.DiscoveryScope(regions=(), timeout_seconds=60))
    flat = json.dumps(inventory.to_dict())
    assert payload["credentials"]["token"] not in flat and payload["credentials"]["registry_password"] not in flat

    cluster = inventory.section(d.KUBERNETES)
    assert not cluster.denied, [a.message for a in cluster.access]
    own = cluster.items[0]
    assert own.kind == "k8s:cluster" and str(own.version).startswith("v1.") and own.counts["nodes"] >= 1
    namespaces = {i.name: i for i in cluster.items if i.kind == "k8s:namespace"}
    assert {"kube-system", "ingress-nginx", payload["identity"]["namespace"]} <= set(namespaces)
    assert namespaces[payload["identity"]["namespace"]].launchpad_managed

    workloads = inventory.section(d.CONTAINERS)
    assert not workloads.denied
    assert any(i.name == "ingress-nginx-controller" and i.attributes["namespace"] == "ingress-nginx" for i in workloads.items)
    assert not [i for i in workloads.items if "env" in json.dumps(i.attributes).lower()]

    traffic = inventory.section(d.LOAD_BALANCERS)
    assert not traffic.denied
    assert any(i.kind == "k8s:service" and i.name == "ingress-nginx-controller" for i in traffic.items)
    assert inventory.section(d.DATABASES).access[0].status == d.ACCESS_UNSUPPORTED
