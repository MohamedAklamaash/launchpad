"""The agent's own guarantees, tested without a cluster: signature, expiry, replay, infrastructure
binding, body digest, the allowlist (namespace, verbs, cluster scope, subresources), and the loop's
behaviour on a revoked token. Run: pytest k8s-agent/tests (needs cryptography)."""
import base64
import hashlib
import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import agent as agent_module
from agent import (
    Agent,
    Allowlist,
    Refused,
    Verifier,
    body_digest,
    canonical,
)

INFRA = str(uuid.uuid4())
NAMESPACE = "launchpad"
RULES = [
    {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["create", "delete", "get", "list", "patch"]},
    {"apiGroups": [""], "resources": ["configmaps", "services"], "verbs": ["create", "delete", "get", "list", "patch"]},
    {"apiGroups": [""], "resources": ["pods", "events"], "verbs": ["get", "list"]},
    {"apiGroups": [""], "resources": ["pods/log"], "verbs": ["get"]},
    {"apiGroups": [""], "resources": ["serviceaccounts"], "verbs": ["delete"], "resourceNames": ["launchpad-deployer"]},
]
CLUSTER_RULES = [{"apiGroups": [""], "resources": ["nodes", "namespaces"], "verbs": ["get", "list"]}]


class Signer:
    def __init__(self):
        self.key = Ed25519PrivateKey.generate()

    @property
    def public_b64(self):
        raw = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return base64.b64encode(raw).decode()

    def command(self, method="GET", path="/version", query=(), body=None, *, infra=INFRA, iat=None, exp=None,
                command_id=None, signature=None):
        now = time.time()
        command = {
            "id": command_id or uuid.uuid4().hex, "infra_id": infra, "method": method, "path": path,
            "query": [list(q) for q in query], "body_sha256": body_digest(body), "iat": iat if iat is not None else now,
            "exp": exp if exp is not None else now + 60, "body": body,
        }
        command["signature"] = signature or base64.b64encode(self.key.sign(canonical(command))).decode()
        return command


@pytest.fixture
def signer():
    return Signer()


@pytest.fixture
def verifier(signer):
    return Verifier(signer.public_b64, INFRA)


def test_a_properly_signed_fresh_command_verifies(signer, verifier):
    verifier.verify(signer.command("POST", "/api/v1/namespaces/launchpad/services", body={"kind": "Service"}))


def test_replay_of_the_same_command_id_is_refused(signer, verifier):
    command = signer.command()
    verifier.verify(command)
    with pytest.raises(Refused, match="replay"):
        verifier.verify(command)


def test_expired_and_future_commands_are_refused(signer, verifier):
    with pytest.raises(Refused, match="expired"):
        verifier.verify(signer.command(iat=time.time() - 400, exp=time.time() - 120))
    with pytest.raises(Refused, match="future"):
        verifier.verify(signer.command(iat=time.time() + 600, exp=time.time() + 660))
    with pytest.raises(Refused, match="window"):
        verifier.verify(signer.command(iat=time.time(), exp=time.time() + 3600))


def test_a_command_signed_by_another_key_or_tampered_after_signing_is_refused(signer, verifier):
    other = Signer()
    with pytest.raises(Refused, match="signature"):
        verifier.verify(other.command())
    tampered = signer.command("GET", "/api/v1/namespaces/launchpad/pods")
    tampered["path"] = "/api/v1/namespaces/kube-system/secrets"
    with pytest.raises(Refused, match="signature"):
        verifier.verify(tampered)
    body_swapped = signer.command("POST", "/api/v1/namespaces/launchpad/services", body={"a": 1})
    body_swapped["body"] = {"a": 2}
    with pytest.raises(Refused, match="digest"):
        verifier.verify(body_swapped)


def test_a_stolen_agent_token_alone_cannot_issue_commands(signer, verifier):
    """Holding the poll token lets an attacker *receive* commands; issuing one needs the signing key
    Launchpad never sends anywhere. An unsigned or self-signed command is refused."""
    unsigned = signer.command()
    unsigned["signature"] = base64.b64encode(b"\0" * 64).decode()
    with pytest.raises(Refused):
        verifier.verify(unsigned)
    with pytest.raises(Refused, match="another infrastructure"):
        verifier.verify(signer.command(infra=str(uuid.uuid4())))


@pytest.fixture
def allowlist():
    return Allowlist(NAMESPACE, RULES, CLUSTER_RULES)


@pytest.mark.parametrize("method,path,query", [
    ("GET", "/version", []),
    ("POST", "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews", []),
    ("GET", "/api/v1/namespaces/launchpad/pods", [("labelSelector", "app=orders")]),
    ("GET", "/api/v1/namespaces/launchpad/pods/orders-abc/log", [("tailLines", "100")]),
    ("GET", "/api/v1/namespaces/launchpad/pods/orders-abc/log", [("follow", "False"), ("timestamps", "True")]),
    ("GET", "/api/v1/namespaces/launchpad/pods", [("watch", "false")]),
    ("POST", "/apis/apps/v1/namespaces/launchpad/deployments", []),
    ("PATCH", "/apis/apps/v1/namespaces/launchpad/deployments/orders", []),
    ("DELETE", "/apis/apps/v1/namespaces/launchpad/deployments/orders", []),
    ("DELETE", "/api/v1/namespaces/launchpad/serviceaccounts/launchpad-deployer", []),
    ("GET", "/api/v1/nodes", []),
    ("GET", "/api/v1/namespaces", []),
    ("GET", "/api/v1/namespaces/kube-system", []),
])
def test_calls_the_policy_grants_pass(allowlist, method, path, query):
    allowlist.check(method, path, query)


@pytest.mark.parametrize("method,path,query,why", [
    ("GET", "/api/v1/namespaces/kube-system/pods", [], "another namespace"),
    ("GET", "/api/v1/namespaces/launchpad/secrets", [], "outside the Launchpad policy"),
    ("POST", "/api/v1/namespaces/launchpad/pods/orders/exec", [], "outside the Launchpad policy"),
    ("GET", "/api/v1/namespaces/launchpad/pods/orders/portforward", [], "outside the Launchpad policy"),
    ("DELETE", "/apis/apps/v1/namespaces/launchpad/deployments", [], "outside the Launchpad policy"),
    ("DELETE", "/api/v1/namespaces/launchpad/serviceaccounts/default", [], "outside the Launchpad policy"),
    ("POST", "/apis/rbac.authorization.k8s.io/v1/namespaces/launchpad/roles", [], "outside the Launchpad policy"),
    ("DELETE", "/api/v1/namespaces/launchpad", [], "cluster-wide writes"),
    ("POST", "/api/v1/namespaces", [], "cluster-wide writes"),
    ("GET", "/api/v1/persistentvolumes", [], "outside the Launchpad policy"),
    ("GET", "/api/v1/namespaces/launchpad/pods", [("watch", "true")], "watch"),
    ("GET", "/api/v1/namespaces/launchpad/pods/x/log", [("follow", "true")], "watch"),
    ("GET", "/api/v1/namespaces/launchpad/pods/../../kube-system/secrets", [], "unsafe segment"),
    ("GET", "https://evil.example/api/v1/namespaces/launchpad/pods", [], "absolute"),
    ("GET", "/healthz", [], "not a Kubernetes API path"),
    ("OPTIONS", "/api/v1/namespaces/launchpad/pods", [], "not allowed"),
    ("GET", "/apis/apps/v1/namespaces/launchpad/deployments/a/scale/extra", [], "deeper"),
])
def test_everything_else_is_refused_before_it_reaches_the_api_server(allowlist, method, path, query, why):
    with pytest.raises(Refused, match=why):
        allowlist.check(method, path, query)


def test_without_cluster_rules_cluster_reads_are_refused():
    with pytest.raises(Refused):
        Allowlist(NAMESPACE, RULES).check("GET", "/api/v1/nodes", [])


class _ApiServer(BaseHTTPRequestHandler):
    seen: ClassVar[list] = []

    def _answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        self.seen.append(("GET", self.path, self.headers.get("Authorization")))
        if self.path == "/version":
            return self._answer(200, {"gitVersion": "v1.31.2"})
        return self._answer(403, {"kind": "Status", "code": 403, "reason": "Forbidden"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.seen.append(("POST", self.path, json.loads(self.rfile.read(length) or b"null")))
        return self._answer(201, {"kind": "Service", "metadata": {"name": "orders"}})

    def log_message(self, *_a):
        pass


class _Launchpad(BaseHTTPRequestHandler):
    commands: ClassVar[list] = []
    results: ClassVar[list] = []
    revoked = False

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.headers.get("Authorization") != "Bearer agent-token" or self.revoked:
            self.send_response(401)
            self.end_headers()
            return
        if self.path == "/api" + agent_module.POLL_PATH:
            if self.commands:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"command": self.commands.pop(0)}).encode())
            else:
                self.send_response(204)
                self.end_headers()
        elif self.path == "/api" + agent_module.RESULT_PATH:
            self.results.append(payload)
            self.send_response(200)
            self.end_headers()

    def log_message(self, *_a):
        pass


@pytest.fixture
def servers(tmp_path):
    api = HTTPServer(("127.0.0.1", 0), _ApiServer)
    launchpad = HTTPServer(("127.0.0.1", 0), _Launchpad)
    for server in (api, launchpad):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    _ApiServer.seen, _Launchpad.commands, _Launchpad.results, _Launchpad.revoked = [], [], [], False
    token_file = tmp_path / "sa-token"
    token_file.write_text("sa-token-value")
    yield api, launchpad, str(token_file)
    api.shutdown()
    launchpad.shutdown()


def _agent(signer, servers, monkeypatch):
    api, launchpad, sa_token = servers
    monkeypatch.setattr(agent_module, "_opener", lambda cafile=None, insecure_http=False: agent_module.urllib.request.build_opener(agent_module._NoRedirect()))
    return Agent({
        "url": f"http://127.0.0.1:{launchpad.server_port}/api", "infra_id": INFRA, "token": "agent-token",
        "namespace": NAMESPACE, "public_key": signer.public_b64, "namespace_rules": RULES,
        "sa_token_path": sa_token, "api_server": f"http://127.0.0.1:{api.server_port}", "allow_http": True,
    })


def test_the_loop_executes_a_signed_command_with_its_own_sa_token_and_reports(signer, servers, monkeypatch):
    agent = _agent(signer, servers, monkeypatch)
    _Launchpad.commands.append(signer.command("GET", "/version"))
    _Launchpad.commands.append(signer.command("POST", "/api/v1/namespaces/launchpad/services", body={"kind": "Service"}))
    assert agent.poll_once() and agent.poll_once() and agent.poll_once()  # two commands, then a 204
    assert _ApiServer.seen[0] == ("GET", "/version", "Bearer sa-token-value")
    assert _ApiServer.seen[1] == ("POST", "/api/v1/namespaces/launchpad/services", {"kind": "Service"})
    assert [r["status"] for r in _Launchpad.results] == [200, 201]
    assert _Launchpad.results[0]["body"]["gitVersion"] == "v1.31.2"


def test_a_refused_command_never_reaches_the_api_server_but_is_reported(signer, servers, monkeypatch):
    agent = _agent(signer, servers, monkeypatch)
    _Launchpad.commands.append(signer.command("GET", "/api/v1/namespaces/kube-system/secrets"))
    forged = Signer().command("GET", "/version")
    _Launchpad.commands.append(forged)
    agent.poll_once()
    agent.poll_once()
    assert _ApiServer.seen == []
    assert [r["status"] for r in _Launchpad.results] == [0, 0]
    assert "another namespace" in _Launchpad.results[0]["error"] and "signature" in _Launchpad.results[1]["error"]


def test_api_server_denials_come_back_as_their_status(signer, servers, monkeypatch):
    agent = _agent(signer, servers, monkeypatch)
    _Launchpad.commands.append(signer.command("GET", "/api/v1/namespaces/launchpad/pods"))
    agent.poll_once()
    assert _Launchpad.results[0]["status"] == 403 and _Launchpad.results[0]["body"]["reason"] == "Forbidden"


def test_a_revoked_token_stops_the_loop(signer, servers, monkeypatch):
    agent = _agent(signer, servers, monkeypatch)
    _Launchpad.revoked = True
    assert agent.poll_once() is False
    assert agent.run() == 3


def test_https_is_required_unless_the_test_switch_is_set(signer, servers):
    with pytest.raises(ValueError, match="https"):
        Agent({"url": "http://launchpad.example", "infra_id": INFRA, "token": "t", "namespace": NAMESPACE,
               "public_key": signer.public_b64, "namespace_rules": RULES})


def test_canonical_form_is_stable_and_excludes_the_body(signer):
    command = signer.command("POST", "/api/v1/namespaces/launchpad/services", body={"z": 1, "a": 2})
    fields = json.loads(canonical(command))
    assert set(fields) == {"id", "infra_id", "method", "path", "query", "body_sha256", "iat", "exp"}
    assert fields["body_sha256"] == hashlib.sha256(b'{"a":2,"z":1}').hexdigest()
