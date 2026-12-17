"""Agent mode for a bring-your-own Kubernetes cluster Launchpad cannot dial (byo/agent.py).

Onboarding in agent mode stores no ServiceAccount token: it mints a per-cluster agent token (hash
kept) and an Ed25519 signing key (sealed), and returns the token and the public key once. The
agent's poll and result endpoints are token-authenticated; a command is signed here and verified
by the agent's own code (k8s-agent/agent.py, tested in k8s-agent/tests); AgentTransport is the
ClusterTransport over that channel, with the fixed offline/timeout/revoked semantics teardown relies on.
"""
import base64
import json
import os
import sys
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "k8s-agent"))

CLUSTER_UID = "5b0c6e1a-6d4e-4b8f-9a0e-1f2e3d4c5b6a"
REGISTRY_TEST_PASSWORD = "registry-credential-for-this-test-only"


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    settings.BYO_AGENT_IMAGE = "registry.example/launchpad-k8s-agent:test"
    yield fake.InfraQueue
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _infra(code="onprem"):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="byo", compute_type="byo_k8s",
        max_cpu=4, max_memory=8, code=code, organization_id=uuid.uuid4(),
    )
    Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra, infra.issue_onboarding_token()


def _agent_identity(**overrides):
    identity = {
        "server": "https://10.0.0.5:6443", "namespace": "launchpad", "service_account": "launchpad-deployer",
        "cluster_uid": CLUSTER_UID, "ingress_class": "nginx", "ingress_namespace": None, "registry": None,
        "connect_mode": "agent",
    }
    identity.update(overrides)
    return identity


def _onboard(identity=None, credentials=None):
    from api.views.infrastructure import infrastructure_onboarding_callback

    infra, token = _infra()
    payload = {
        "infra_id": str(infra.id), "onboarding_token": token, "account_id": infra.code, "provider": "byo",
        "identity": identity if identity is not None else _agent_identity(),
        "credentials": credentials if credentials is not None else {"token": None}, "policy_version": 2, "mock": False,
    }
    request = APIRequestFactory().post("/api/v1/infrastructures/onboarding/callback/", payload, format="json")
    response = infrastructure_onboarding_callback(request)
    infra.refresh_from_db()
    return infra, response


def _poll(infra, token, **body):
    from api.views.cluster_agent import agent_poll

    request = APIRequestFactory().post(
        "/api/v1/infrastructures/agents/k8s/poll/", {"infra_id": str(infra.id), "agent_version": "1", **body},
        format="json", HTTP_AUTHORIZATION=f"Bearer {token}",
    )
    return agent_poll(request)


def _result(infra, token, command_id, status, body, error=""):
    from api.views.cluster_agent import agent_result

    request = APIRequestFactory().post(
        "/api/v1/infrastructures/agents/k8s/result/",
        {"infra_id": str(infra.id), "command_id": command_id, "status": status, "body": body, "error": error},
        format="json", HTTP_AUTHORIZATION=f"Bearer {token}",
    )
    return agent_result(request)


@pytest.fixture
def fast(settings):
    settings.BYO_AGENT_POLL_WAIT_SECONDS = 0
    settings.BYO_AGENT_COMMAND_TIMEOUT_SECONDS = 5


# ── onboarding ─────────────────────────────────────────────────────────────────────

def test_agent_mode_onboarding_stores_no_token_and_returns_the_agent_material_once():
    from api.cloud_providers.byo import agent, cluster
    from api.cloud_providers.byo.agent import AgentTransport
    from api.cloud_providers.byo.transport import connect_mode, transport_for

    infra, response = _onboard()
    assert response.status_code == 202, response.data
    material = response.data["agent"]
    assert material["token"].startswith("lpa_") and material["image"] == "registry.example/launchpad-k8s-agent:test"
    assert material["rules"]["namespace_rules"] and material["rules"]["cluster_rules"] == []
    assert any(r["resources"] == ["deployments"] for r in material["rules"]["namespace_rules"])
    assert infra.provider_identity["connect_mode"] == "agent"
    assert infra.provider_identity["agent_token_hash"] == agent.hash_token(material["token"])
    assert infra.provider_identity["agent_public_key"] == material["public_key"]
    assert material["token"] not in json.dumps(infra.provider_identity)
    sealed = cluster.open_credential(infra, require_token=False)
    assert "token" not in sealed and sealed["agent_signing_key"]
    assert infra.provider_credential.startswith("enc:v1:") and sealed["agent_signing_key"] not in infra.provider_credential
    assert connect_mode(infra) == "agent" and isinstance(transport_for(infra), AgentTransport)
    assert agent.is_agent_mode(infra)


def test_agent_cluster_rules_follow_the_discovery_grant():
    """Cluster-wide reads are forwarded only when the script created the discovery ClusterRole."""
    _infra, response = _onboard(_agent_identity(discovery=True))
    assert response.status_code == 202, response.data
    cluster_rules = response.data["agent"]["rules"]["cluster_rules"]
    assert cluster_rules and all(set(r["verbs"]) <= {"get", "list"} for r in cluster_rules)
    assert any("nodes" in r["resources"] for r in cluster_rules)


def test_agent_mode_accepts_a_private_api_server_but_never_dials_it(monkeypatch):
    """The whole point: the API server may be private. pin() is not consulted in agent mode."""
    monkeypatch.setattr("api.cloud_providers.adapters.byo.pin", lambda *a, **k: pytest.fail("pin() must not run in agent mode"))
    _infra, response = _onboard(_agent_identity(server="https://192.168.1.10:6443"))
    assert response.status_code == 202, response.data


def test_agent_mode_refuses_a_service_account_token_in_the_callback():
    _infra, response = _onboard(credentials={"token": "A" * 40})
    assert response.status_code == 400 and "must be absent in agent mode" in response.data["error"]


def test_unknown_connect_mode_is_rejected_before_the_token_is_burned():
    infra, response = _onboard(_agent_identity(connect_mode="telepathy"))
    assert response.status_code == 400 and "connect_mode" in response.data["error"]
    assert infra.onboarding_token_used_at is None


def test_direct_mode_onboarding_is_unchanged_and_returns_no_agent_material():
    identity = _agent_identity(server="https://k8s.acme.example:6443", connect_mode="direct",
                               ca_data=base64.b64encode(b"-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n").decode())
    with patch("api.cloud_providers.adapters.byo.pin"), patch("api.cloud_providers.byo.cluster.normalize_ca", return_value="Q0E="):
        infra, response = _onboard(identity, credentials={"token": "A" * 40})
    assert response.status_code == 202, response.data
    assert "agent" not in response.data and infra.provider_identity["connect_mode"] == "direct"


def test_cluster_access_is_refused_in_agent_mode():
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.registry import adapter_for

    infra, _ = _onboard()
    with pytest.raises(ProvisioningUnavailable, match="agent mode"):
        adapter_for("byo").cluster_access(infra, None)


# ── poll / result ──────────────────────────────────────────────────────────────────

def test_poll_needs_the_live_agent_token(fast):
    from api.cloud_providers.byo import agent

    infra, response = _onboard()
    token = response.data["agent"]["token"]
    assert _poll(infra, "lpa_wrong").status_code == 401
    assert _poll(infra, "").status_code == 401
    assert _poll(infra, token).status_code == 204
    assert agent.is_online(infra)
    other, _ = _infra("other")
    assert _poll(other, token).status_code == 401


def test_poll_hands_out_a_signed_command_and_result_completes_it(fast, monkeypatch):
    from agent import (
        Verifier,  # the real agent's verifier, against the key Launchpad issued
    )
    from api.cloud_providers.byo import agent
    from api.models.cluster_agent import ClusterAgentCommand

    infra, response = _onboard()
    token, public_key = response.data["agent"]["token"], response.data["agent"]["public_key"]
    _poll(infra, token)
    signed = agent.sign_command(infra, "GET", "/api/v1/namespaces/launchpad/pods", {"labelSelector": "app=x"})
    agent.queue_command(infra, signed, timeout=30)

    polled = _poll(infra, token)
    assert polled.status_code == 200
    command = polled.data["command"]
    assert command["method"] == "GET" and command["query"] == [["labelSelector", "app=x"]]
    Verifier(public_key, str(infra.id)).verify(command)
    assert ClusterAgentCommand.objects.get(id=command["id"]).status == "RUNNING"

    assert _result(infra, token, command["id"], 200, {"items": []}).status_code == 200
    row = ClusterAgentCommand.objects.get(id=command["id"])
    assert row.status == "DONE" and row.result_status == 200 and row.result_body == {"items": []}
    assert _result(infra, token, command["id"], 200, {}).status_code == 404, "a finished command cannot be rewritten"
    assert _result(infra, "lpa_wrong", command["id"], 200, {}).status_code == 401


def test_result_for_another_infrastructures_command_is_not_found(fast):
    from api.cloud_providers.byo import agent
    from api.models.cluster_agent import ClusterAgentCommand

    victim, _response_a = _onboard()
    attacker, response_b = _onboard()
    command = agent.queue_command(victim, agent.sign_command(victim, "GET", "/version"), timeout=30)
    assert _result(attacker, response_b.data["agent"]["token"], str(command.id), 200, {"gitVersion": "forged"}).status_code == 404
    assert ClusterAgentCommand.objects.get(id=command.id).status == "PENDING"


# ── transport ──────────────────────────────────────────────────────────────────────

def _answering_agent(infra, token, answer):
    """A fake agent: on each wait tick, poll Launchpad and answer the command with `answer`."""
    def tick(_seconds):
        polled = _poll(infra, token)
        if polled.status_code == 200:
            status, body = answer(polled.data["command"])
            _result(infra, token, polled.data["command"]["id"], status, body)
    return tick


def test_agent_transport_round_trips_a_request_through_the_queue(fast):
    from api.cloud_providers.byo.agent import AgentTransport

    infra, response = _onboard()
    token = response.data["agent"]["token"]
    _poll(infra, token)
    seen = []

    def answer(command):
        seen.append(command)
        return 201, {"kind": "Service", "metadata": {"name": "orders"}}

    transport = AgentTransport(infra, timeout=5, sleep=_answering_agent(infra, token, answer))
    status, body = transport.request("POST", "/api/v1/namespaces/launchpad/services", body={"kind": "Service"})
    assert status == 201 and body["metadata"]["name"] == "orders"
    assert seen[0]["body"] == {"kind": "Service"} and seen[0]["body_sha256"]


def test_agent_transport_reports_offline_without_queueing(fast):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.agent import AgentTransport
    from api.models.cluster_agent import ClusterAgentCommand
    from api.services import provisioning_messages as msg

    infra, _ = _onboard()
    with pytest.raises(ProvisioningUnavailable, match=msg.BYO_AGENT_OFFLINE):
        AgentTransport(infra, timeout=1, sleep=lambda s: None).request("GET", "/version")
    assert not ClusterAgentCommand.objects.filter(infrastructure=infra).exists()


def test_agent_transport_times_out_and_expires_the_command(fast):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.agent import AgentTransport
    from api.models.cluster_agent import ClusterAgentCommand

    infra, response = _onboard()
    _poll(infra, response.data["agent"]["token"])
    clock = iter([0, 0, 100, 100, 100])
    with pytest.raises(ProvisioningUnavailable, match="did not answer a command"):
        AgentTransport(infra, timeout=5, sleep=lambda s: None, clock=lambda: next(clock)).request("GET", "/version")
    assert ClusterAgentCommand.objects.get(infrastructure=infra).status == "EXPIRED"


def test_agent_transport_returns_401_once_the_agent_is_forgotten(fast):
    """Teardown's revocation proof: after forget(), the transport answers 401 and the agent's next poll is 401."""
    from api.cloud_providers.byo import agent
    from api.cloud_providers.byo.agent import AgentTransport
    from api.models.cluster_agent import ClusterAgent

    infra, response = _onboard()
    token = response.data["agent"]["token"]
    _poll(infra, token)
    assert ClusterAgent.objects.filter(infrastructure=infra).exists()
    agent.forget(infra)
    assert AgentTransport(infra, timeout=1, sleep=lambda s: None).request("GET", "/version") == (401, {})
    assert _poll(infra, token).status_code == 401
    assert not ClusterAgent.objects.filter(infrastructure=infra).exists()
    assert "agent_token_hash" not in infra.provider_identity


def test_a_refused_command_becomes_a_fixed_message_without_cluster_details(fast):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.agent import AgentTransport

    infra, response = _onboard()
    token = response.data["agent"]["token"]
    _poll(infra, token)
    tick = _answering_agent(infra, token, lambda c: (0, {}))
    with pytest.raises(ProvisioningUnavailable, match="refused a command"):
        AgentTransport(infra, timeout=5, sleep=tick).request("GET", "/api/v1/namespaces/kube-system/secrets")


def test_signed_commands_bind_infrastructure_method_path_query_and_body():
    from agent import Refused, Verifier
    from api.cloud_providers.byo import agent

    infra, response = _onboard()
    public_key = response.data["agent"]["public_key"]
    command = agent.sign_command(infra, "patch", "/apis/apps/v1/namespaces/launchpad/deployments/orders",
                                 {"fieldManager": "launchpad"}, {"spec": {"replicas": 0}})
    assert command["method"] == "PATCH"
    Verifier(public_key, str(infra.id)).verify(command)
    for field, value in (("path", "/api/v1/namespaces/kube-system/secrets"), ("method", "DELETE"),
                         ("query", [["fieldManager", "evil"]]), ("infra_id", str(uuid.uuid4()))):
        tampered = {**command, field: value}
        with pytest.raises(Refused):
            Verifier(public_key, str(infra.id)).verify(tampered)
    _other, other_response = _onboard()
    with pytest.raises(Refused, match="signature"):
        Verifier(other_response.data["agent"]["public_key"], str(infra.id)).verify(command)


# ── provisioning ───────────────────────────────────────────────────────────────────

def test_provision_waits_for_the_agent_then_probes_through_it(fast, monkeypatch):
    from api.cloud_providers.byo import agent
    from api.models.environment import Environment
    from api.services.terraform_worker import TerraformWorker

    infra, response = _onboard()
    token = response.data["agent"]["token"]
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)

    def answer(command):
        if command["path"] == "/version":
            return 200, {"gitVersion": "v1.31.2"}
        return 201, {"status": {"allowed": True}}

    tick = _answering_agent(infra, token, answer)
    # The worker waits for the first poll (the script applies the Deployment after the callback).
    monkeypatch.setattr(agent, "wait_for_agent", lambda i, **k: (tick(0), True)[1])
    monkeypatch.setattr("api.cloud_providers.byo.agent.AgentTransport.__init__",
                        lambda self, infra, timeout=None, sleep=None, clock=None: _init(self, infra, tick))
    TerraformWorker.provision(str(infra.id))
    environment = Environment.objects.get(infrastructure=infra)
    assert environment.status == "ACTIVE", environment.error_message
    assert "Connected to Kubernetes v1.31.2" in environment.logs
    assert environment.cluster_arn == "https://10.0.0.5:6443"


def _init(self, infra, tick):
    import time

    self.infra, self.timeout, self.sleep, self.clock = infra, 5, tick, time.monotonic


def test_provision_fails_readably_when_the_agent_never_connects(fast, monkeypatch):
    from api.models.environment import Environment
    from api.services import provisioning_messages as msg
    from api.services.terraform_worker import TerraformWorker

    infra, _ = _onboard()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("api.cloud_providers.byo.agent.wait_for_agent", lambda i, **k: False)
    TerraformWorker.provision(str(infra.id))
    environment = Environment.objects.get(infrastructure=infra)
    assert environment.status == "ERROR" and environment.error_message == msg.BYO_AGENT_CONNECTED_LATE
    assert environment.logs == msg.BYO_AGENT_WAITING


def test_destroy_forgets_the_agent_too(fast):
    from api.cloud_providers.registry import adapter_for
    from api.models.cluster_agent import ClusterAgent

    infra, response = _onboard()
    _poll(infra, response.data["agent"]["token"])
    adapter_for("byo").provisioner_for("byo_k8s").destroy(infra)
    infra.refresh_from_db()
    assert infra.provider_credential is None and "agent_token_hash" not in infra.provider_identity
    assert not ClusterAgent.objects.filter(infrastructure=infra).exists()


# ── internal relay ─────────────────────────────────────────────────────────────────

def test_relay_runs_one_call_over_the_agent_transport(fast, monkeypatch):
    from api.views.infrastructure_internal import infrastructure_agent_relay

    infra, response = _onboard()
    token = response.data["agent"]["token"]
    _poll(infra, token)
    monkeypatch.setattr("api.cloud_providers.byo.agent.AgentTransport.__init__",
                        lambda self, infra, timeout=None, sleep=None, clock=None: _init(
                            self, infra, _answering_agent(infra, token, lambda c: (200, {"gitVersion": "v1.31.2"}))))
    request = APIRequestFactory().post("/internal", {
        "infrastructure_id": str(infra.id), "method": "GET", "path": "/version", "params": {}, "body": None,
    }, format="json")
    answer = infrastructure_agent_relay(request)
    assert answer.status_code == 200 and answer.data == {"status": 200, "body": {"gitVersion": "v1.31.2"}}
    assert answer["Cache-Control"] == "no-store"


def test_relay_is_not_found_for_a_direct_mode_or_unknown_infrastructure(fast):
    from api.views.infrastructure_internal import infrastructure_agent_relay

    identity = _agent_identity(server="https://k8s.acme.example:6443", connect_mode="direct")
    with patch("api.cloud_providers.adapters.byo.pin"), patch("api.cloud_providers.byo.cluster.normalize_ca", return_value="Q0E="):
        direct, response = _onboard(identity, credentials={"token": "A" * 40})
    assert response.status_code == 202
    for infra_id in (str(direct.id), str(uuid.uuid4())):
        request = APIRequestFactory().post("/internal", {"infrastructure_id": infra_id, "method": "GET", "path": "/version"}, format="json")
        assert infrastructure_agent_relay(request).status_code == 404


def test_relay_reports_an_offline_agent_as_409(fast):
    from api.services import provisioning_messages as msg
    from api.views.infrastructure_internal import infrastructure_agent_relay

    infra, _ = _onboard()
    request = APIRequestFactory().post("/internal", {"infrastructure_id": str(infra.id), "method": "GET", "path": "/version"}, format="json")
    answer = infrastructure_agent_relay(request)
    assert answer.status_code == 409 and answer.data["error"] == msg.BYO_AGENT_OFFLINE


def test_relay_rejects_an_unsafe_path_or_method(fast):
    from api.views.infrastructure_internal import infrastructure_agent_relay

    infra, _ = _onboard()
    for method, path in (("GET", "https://evil/x"), ("TRACE", "/version"), ("GET", "/a b")):
        request = APIRequestFactory().post("/internal", {"infrastructure_id": str(infra.id), "method": method, "path": path}, format="json")
        assert infrastructure_agent_relay(request).status_code == 400


# ── rotation ───────────────────────────────────────────────────────────────────────

def test_refresh_with_rotate_rekeys_the_agent_and_the_old_token_stops_at_once(fast):
    from agent import Refused, Verifier
    from api.cloud_providers.byo import agent
    from api.cloud_providers.registry import adapter_for

    infra, response = _onboard()
    old_token, old_key = response.data["agent"]["token"], response.data["agent"]["public_key"]
    assert _poll(infra, old_token).status_code == 204

    assert adapter_for("byo").refresh_response_extras(infra, {"discovery": False}) == {}, "no rotation unless asked"
    extras = adapter_for("byo").refresh_response_extras(infra, {"rotate_agent_token": True})
    new_token, new_key = extras["agent"]["token"], extras["agent"]["public_key"]
    assert new_token != old_token and new_key != old_key and extras["agent"]["rules"]["namespace_rules"]
    infra.refresh_from_db()
    assert infra.provider_identity["agent_token_hash"] == agent.hash_token(new_token)
    assert _poll(infra, old_token).status_code == 401
    assert _poll(infra, new_token).status_code == 204

    command = agent.sign_command(infra, "GET", "/version")
    Verifier(new_key, str(infra.id)).verify(command)
    with pytest.raises(Refused, match="signature"):
        Verifier(old_key, str(infra.id)).verify(command)


def test_rotation_is_refused_for_direct_mode_and_demo_infrastructures(fast):
    from api.cloud_providers.registry import adapter_for

    identity = _agent_identity(server="https://k8s.acme.example:6443", connect_mode="direct",
                               ca_data=base64.b64encode(b"-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n").decode())
    with patch("api.cloud_providers.adapters.byo.pin"), patch("api.cloud_providers.byo.cluster.normalize_ca", return_value="Q0E="):
        direct, response = _onboard(identity, credentials={"token": "A" * 40})
    assert response.status_code == 202
    assert adapter_for("byo").refresh_response_extras(direct, {"rotate_agent_token": True}) == {}


def test_registry_login_works_in_agent_mode_without_a_cluster_token():
    """Teardown deletes pushed image tags with the registry credential; an agent-mode infrastructure
    has no ServiceAccount token or CA to require."""
    from api.cloud_providers.byo import cluster

    infra, response = _onboard(_agent_identity(registry="ghcr.io/acme/launchpad"),
                               credentials={"registry_username": "acme-bot", "registry_password": REGISTRY_TEST_PASSWORD})
    assert response.status_code == 202, response.data
    login = cluster.registry_login(infra)
    assert login["registry"] == "ghcr.io" and login["username"] == "acme-bot" and login["password"] == REGISTRY_TEST_PASSWORD
