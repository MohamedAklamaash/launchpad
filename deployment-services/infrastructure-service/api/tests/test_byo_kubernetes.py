"""Bring-your-own Kubernetes (provider "byo", compute "byo_k8s"): create, onboarding callback,
sealing, the SSRF guard on the API server address, the connection-check provisioner, brokered
cluster access and registry_login. The token must never come back out of any API."""
import base64
import datetime
import json
import os
import socket
import sys
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db

TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJzeXN0ZW06c2VydmljZWFjY291bnQifQ.c2lnbmF0dXJlLW5ldmVyLWxvZ2dlZA"
REGISTRY_PASSWORD = "ghp_registry-password-never-logged"
CLUSTER_UID = "5b0c6e1a-6d4e-4b8f-9a0e-1f2e3d4c5b6a"
PUBLIC_IP = "203.0.113.10"


def _ca_b64():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "kubernetes")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    return base64.b64encode(cert.public_bytes(serialization.Encoding.PEM)).decode()


CA = _ca_b64()


def _resolver(*addresses):
    def resolve(host, port, proto=0):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                for a in addresses]
    return resolve


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    fake.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv("LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS", raising=False)
    monkeypatch.setattr("socket.getaddrinfo", _resolver(PUBLIC_IP))
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    yield fake.InfraQueue
    if previous is not None:
        sys.modules["api.services.infra_queue"] = previous
    else:
        sys.modules.pop("api.services.infra_queue", None)


def _infra(*, code="prod-eu", is_mock=False):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="byo", compute_type="byo_k8s",
        max_cpu=4, max_memory=8, code=code, organization_id=uuid.uuid4(),
    )
    if is_mock:
        Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
        infra.refresh_from_db()
    from api.models.environment import Environment

    Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra, infra.issue_onboarding_token()


def _identity(**overrides):
    identity = {
        "server": "https://k8s.acme.example:6443", "ca_data": CA, "namespace": "launchpad",
        "service_account": "launchpad-deployer", "cluster_uid": CLUSTER_UID, "ingress_class": "nginx",
        "ingress_namespace": None, "registry": "ghcr.io/acme/launchpad",
    }
    identity.update(overrides)
    return identity


def _credentials(**overrides):
    credentials = {"token": TOKEN, "registry_username": "acme-bot", "registry_password": REGISTRY_PASSWORD}
    credentials.update(overrides)
    return credentials


def _post(infra, token, identity=None, credentials=None, **extra):
    from api.views.infrastructure import infrastructure_onboarding_callback

    payload = {
        "infra_id": str(infra.id), "onboarding_token": token, "account_id": infra.code, "provider": "byo",
        "identity": identity if identity is not None else _identity(),
        "credentials": credentials if credentials is not None else _credentials(),
        "policy_version": 1, **extra,
    }
    request = APIRequestFactory().post("/api/v1/infrastructures/onboarding/callback/", payload, format="json")
    return infrastructure_onboarding_callback(request)


# ── endpoint guard ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("server", [
    "http://k8s.acme.example", "https://user:pw@k8s.acme.example", "https://k8s.acme.example/api",
    "https://k8s.acme.example?x=1", "ftp://k8s.acme.example", "", None, "https://",
])
def test_server_shape_is_refused(server):
    from shared.k8s.endpoint import UnsafeEndpoint, parse_server

    with pytest.raises(UnsafeEndpoint):
        parse_server(server)


@pytest.mark.parametrize("address", [
    "169.254.169.254", "169.254.10.1", "100.100.100.200", "0.0.0.0", "224.0.0.1", "::", "fe80::1",
    "fd00:ec2::254", "::ffff:169.254.169.254", "127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1",
    "100.64.0.1", "::1", "fd12:3456::1", "::ffff:10.0.0.1", "::a9fe:a9fe", "64:ff9b::a9fe:a9fe",
    "64:ff9b:1::a00:1", "2001:0:4136:e378:8000:63bf:3fff:fdd2",
])
def test_internal_addresses_are_refused(address):
    from shared.k8s.endpoint import UnsafeEndpoint, pin

    with pytest.raises(UnsafeEndpoint):
        pin("https://k8s.acme.example", resolver=_resolver(address))


def test_any_internal_record_refuses_the_whole_name():
    from shared.k8s.endpoint import UnsafeEndpoint, pin

    with pytest.raises(UnsafeEndpoint):
        pin("https://k8s.acme.example", resolver=_resolver(PUBLIC_IP, "169.254.169.254"))


def test_public_name_is_pinned_to_the_vetted_address_with_sni():
    from shared.k8s.endpoint import pin

    pinned = pin("https://K8S.acme.example.:6443/", resolver=_resolver(PUBLIC_IP))
    assert pinned.url == f"https://{PUBLIC_IP}:6443"
    assert pinned.tls_server_name == "k8s.acme.example"
    literal = pin(f"https://{PUBLIC_IP}", resolver=_resolver("10.0.0.1"))
    assert literal.url == f"https://{PUBLIC_IP}:443" and literal.tls_server_name is None


def test_private_switch_admits_loopback_but_never_metadata(monkeypatch):
    from shared.k8s.endpoint import UnsafeEndpoint, pin

    monkeypatch.setenv("LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS", "true")
    assert pin("https://127.0.0.1:41000").url == "https://127.0.0.1:41000"
    with pytest.raises(UnsafeEndpoint):
        pin("https://169.254.169.254")


def test_private_switch_is_refused_in_production(monkeypatch):
    from shared.k8s.endpoint import UnsafeEndpoint, allow_private_endpoints

    monkeypatch.setenv("LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS", "true")
    monkeypatch.setenv("DEPLOY_ENV", "production")
    with pytest.raises(UnsafeEndpoint):
        allow_private_endpoints()


# ── catalog and create ────────────────────────────────────────────────────────────

def test_catalog_entry_is_kubernetes_with_no_region_or_databases():
    from shared.cloud_catalog import (
        KUBERNETES,
        compute_kind,
        get_provider,
        provider_of_compute,
    )

    byo = get_provider("byo")
    assert byo.compute_ids() == ["byo_k8s"] and byo.regions == [] and byo.databases == ()
    assert compute_kind("byo_k8s") == KUBERNETES and provider_of_compute("byo_k8s") is byo
    assert byo.onboarding_script == "create_k8s_service_account.sh"


def test_real_clusters_are_opt_in_through_real_provisioning_providers(settings):
    from api.cloud_providers.registry import provider_capabilities

    settings.DEMO_MODE = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    byo = next(p for p in provider_capabilities() if p["id"] == "byo")
    assert byo["available"] is False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    byo = next(p for p in provider_capabilities() if p["id"] == "byo")
    assert byo["available"] is True and byo["status"] == "ga"
    assert {k: byo["compute"][0][k] for k in ("id", "label", "kind", "enabled")} == {
        "id": "byo_k8s", "label": "Kubernetes (your cluster)", "kind": "kubernetes", "enabled": True}
    assert byo["regions"] == [] and byo["databases"] == []


def test_adapter_validates_the_cluster_name_and_refuses_a_region():
    from api.cloud_providers.registry import adapter_for

    adapter = adapter_for("byo")
    assert adapter.normalize_code(" Prod-EU ") == "prod-eu"
    for bad in ("", None, "prod_eu", "-x", "a" * 64):
        with pytest.raises(ValueError):
            adapter.normalize_code(bad)
    assert adapter.resolve_region(None, {"k": 1}) == (None, {"k": 1})
    with pytest.raises(ValueError):
        adapter.resolve_region("us-east-1", None)


# ── onboarding callback ───────────────────────────────────────────────────────────

def test_callback_seals_the_token_and_never_echoes_it(_env):
    from api.models.infrastructure import Infrastructure
    from api.serializers.infrastructure import InfrastructureSerializer

    infra, token = _infra()
    response = _post(infra, token)
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.is_cloud_authenticated and infra.onboarding_token_used_at is not None
    assert infra.provider_credential.startswith("enc:v1:")
    assert TOKEN not in infra.provider_credential and REGISTRY_PASSWORD not in infra.provider_credential
    assert infra.provider_identity == {
        "server": "https://k8s.acme.example:6443", "namespace": "launchpad", "service_account": "launchpad-deployer",
        "ingress_class": "nginx", "cluster_uid": CLUSTER_UID, "registry": "ghcr.io/acme/launchpad", "ca_data": CA,
        "discovery_scope": "namespace",
        "connect_mode": "direct", "registry_insecure": False, "exposure": "ingress",
    }
    served = json.dumps(InfrastructureSerializer.serialize_instance(Infrastructure.objects.get(id=infra.id)),
                        default=str)
    assert TOKEN not in served and REGISTRY_PASSWORD not in served and "enc:v1:" not in served
    assert TOKEN not in json.dumps(response.data, default=str)
    _env.enqueue_provision.assert_called_once_with(str(infra.id))


@pytest.mark.parametrize("identity,credentials,error", [
    (_identity(server="https://k8s.acme.example/path"), None, "identity.server"),
    (_identity(server="http://k8s.acme.example"), None, "identity.server"),
    (_identity(ca_data="bm90IGEgY2VydA=="), None, "identity.ca_data"),
    (_identity(ca_data="%%%"), None, "identity.ca_data"),
    (_identity(namespace="kube-system"), None, "identity.namespace"),
    (_identity(namespace="Bad_NS"), None, "identity.namespace"),
    (_identity(cluster_uid="nope"), None, "identity.cluster_uid"),
    (_identity(ingress_class="Bad Class"), None, "identity.ingress_class"),
    (_identity(registry="not a registry"), None, "identity.registry"),
    (_identity(), _credentials(token="short"), "credentials.token"),
    (_identity(), _credentials(token=None), "credentials.token"),
    (_identity(), _credentials(registry_password=""), "credentials.registry_password"),
    (_identity(), _credentials(registry_password="x" * 8193), "credentials.registry_password"),
])
def test_callback_rejects_a_bad_identity_without_burning_the_token(identity, credentials, error):
    infra, token = _infra()
    response = _post(infra, token, identity=identity, credentials=credentials)
    assert response.status_code == 400 and error in response.data["error"]
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None and infra.provider_credential is None


def test_callback_accepts_an_ecr_sized_registry_password():
    """An Amazon ECR authorization token (`aws ecr get-login-password`) is about 4.3 KB, over the old 4 KB cap."""
    infra, token = _infra()
    ecr_token = "ZXlKd1lYbHNiMkZrSWpvaV" * 200  # 4,400 characters
    response = _post(infra, token, credentials=_credentials(registry_password=ecr_token))
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.provider_credential and ecr_token not in infra.provider_credential
    from api.cloud_providers.byo import cluster

    assert cluster.registry_login(infra)["password"] == ecr_token


@pytest.mark.parametrize("address", ["169.254.169.254", "10.1.2.3", "127.0.0.1"])
def test_callback_refuses_an_api_server_that_resolves_inside(monkeypatch, address):
    monkeypatch.setattr("socket.getaddrinfo", _resolver(address))
    infra, token = _infra()
    response = _post(infra, token)
    assert response.status_code == 400 and response.data["error"].startswith("identity.server")
    infra.refresh_from_db()
    assert infra.provider_credential is None


@pytest.mark.parametrize("registry,address", [
    ("10.0.0.5/acme/apps", None), ("localhost:5000/acme/apps", None), ("registry.acme.example/apps", "169.254.169.254"),
])
def test_callback_refuses_an_internal_registry(monkeypatch, registry, address):
    if address:
        monkeypatch.setattr("socket.getaddrinfo", _resolver(address))
        monkeypatch.setattr("shared.k8s.endpoint.pin", lambda server, resolver=None: None)
        monkeypatch.setattr("api.cloud_providers.adapters.byo.pin", lambda server: None)
    infra, token = _infra()
    response = _post(infra, token, identity=_identity(registry=registry))
    assert response.status_code == 400 and response.data["error"].startswith("identity.registry"), response.data


def test_an_unresolvable_registry_is_left_to_fail_at_push(monkeypatch):
    import socket as socket_module

    def resolve(host, port, proto=0):
        if host == "registry.only-inside.example":
            raise socket_module.gaierror("no such host")
        return _resolver(PUBLIC_IP)(host, port)

    monkeypatch.setattr("socket.getaddrinfo", resolve)
    infra, token = _infra()
    assert _post(infra, token, identity=_identity(registry="registry.only-inside.example/apps")).status_code == 202


def test_callback_without_a_registry_seals_only_the_token():
    from api.services.provider_onboarding import open_provider_credential

    infra, token = _infra()
    identity = _identity(registry=None)
    assert _post(infra, token, identity=identity, credentials={"token": TOKEN}).status_code == 202
    infra.refresh_from_db()
    assert "registry" not in infra.provider_identity
    assert json.loads(open_provider_credential(infra.provider_credential)) == {"token": TOKEN}


def test_wrong_cluster_name_is_the_uniform_mismatch():
    infra, token = _infra()
    from api.views.infrastructure import infrastructure_onboarding_callback

    payload = {"infra_id": str(infra.id), "onboarding_token": token, "account_id": "other-cluster",
               "provider": "byo", "identity": _identity(), "credentials": _credentials()}
    request = APIRequestFactory().post("/x", payload, format="json")
    assert infrastructure_onboarding_callback(request).status_code in (403, 404)


def test_mock_callback_needs_no_token_or_cluster(settings, monkeypatch):
    settings.DEMO_MODE = True
    monkeypatch.setattr("api.views.aws_availability.is_dev_mode", lambda mode: True)
    infra, token = _infra(is_mock=True)
    identity = _identity(server="https://prod-eu.k8s.mock.invalid", ca_data="", registry=None)
    response = _post(infra, token, identity=identity, credentials={}, mock=True)
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.provider_credential is None and infra.provider_identity["server"].endswith(".mock.invalid")


# ── connection check (provision / destroy) ───────────────────────────────────────

def _onboarded():
    infra, token = _infra()
    assert _post(infra, token).status_code == 202
    infra.refresh_from_db()
    return infra


def test_provision_checks_the_cluster_and_goes_active(monkeypatch):
    from api.cloud_providers.registry import adapter_for
    from api.models.environment import Environment
    from api.services.terraform_worker import TerraformWorker

    infra = _onboarded()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    with patch("api.cloud_providers.byo.cluster.probe", return_value=("v1.31.2", [])) as probe:
        TerraformWorker.provision(str(infra.id))
    probe.assert_called_once()
    assert probe.call_args.args[1] is adapter_for("byo").policy_module()
    env = Environment.objects.get(infrastructure=infra)
    assert env.status == "ACTIVE", env.error_message
    assert env.cluster_arn == "https://k8s.acme.example:6443"
    assert env.ecr_repository_url == "ghcr.io/acme/launchpad" and env.alb_dns is None
    assert "Connected to Kubernetes v1.31.2" in env.logs and TOKEN not in env.logs


def test_provision_names_the_missing_grants(monkeypatch):
    from api.models.environment import Environment
    from api.services.log_redaction import redact_provisioning_text
    from api.services.terraform_worker import TerraformWorker

    infra = _onboarded()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    with patch("api.cloud_providers.byo.cluster.probe",
               return_value=("v1.31.2", ["create deployments", "get pods/log"])):
        TerraformWorker.provision(str(infra.id))
    env = Environment.objects.get(infrastructure=infra)
    assert env.status == "ERROR"
    assert env.error_message == (
        "The Launchpad Role in namespace launchpad is missing: create deployments, get pods/log. "
        "Re-run the onboarding script to restore it.")
    assert redact_provisioning_text(env.error_message).text == env.error_message


def test_provision_is_refused_when_the_flag_is_off(monkeypatch, settings):
    from api.models.environment import Environment
    from api.services.terraform_worker import TerraformWorker

    infra = _onboarded()
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    with patch("api.cloud_providers.byo.cluster.probe") as probe:
        TerraformWorker.provision(str(infra.id))
    probe.assert_not_called()
    assert Environment.objects.get(infrastructure=infra).status != "ACTIVE"


def test_destroy_forgets_the_token(monkeypatch):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.services.terraform_worker import TerraformWorker

    infra = _onboarded()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    TerraformWorker.destroy(str(infra.id))
    assert Infrastructure.objects.get(id=infra.id).provider_credential is None
    assert Environment.objects.get(infrastructure=infra).status == "DESTROYED"


@pytest.mark.parametrize("error,message", [
    ("status_401", "rejected the Launchpad ServiceAccount token"),
    ("status_403", "refused it (HTTP 403)"),
    ("status_500", "answered with an error (HTTP 500)"),
    ("ssl", "did not verify against the CA"),
    ("retried_ssl", "did not verify against the CA"),
    ("ssl_name", "not issued for the host name"),
    ("timeout", "did not answer over HTTPS"),
    ("refused", "refused the connection"),
    ("reset", "closed before it answered"),
])
def test_probe_maps_failures_to_fixed_messages(monkeypatch, error, message):
    """Every failure class gets its own fixed message (DNS is refused earlier, by pin()), and the
    upstream text, which could carry the token, never reaches the message."""
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo import cluster, policy_data
    from kubernetes.client.rest import ApiException
    from urllib3.exceptions import (
        ConnectTimeoutError,
        MaxRetryError,
        NewConnectionError,
        ProtocolError,
        SSLError,
    )

    infra = _onboarded()
    raised = {
        "status_401": ApiException(status=401, reason=TOKEN), "status_403": ApiException(status=403, reason=TOKEN),
        "status_500": ApiException(status=500, reason=TOKEN), "ssl": SSLError(TOKEN),
        "retried_ssl": MaxRetryError(None, "/version/", reason=SSLError(TOKEN)),
        "ssl_name": MaxRetryError(None, "/version/", reason=SSLError(
            f"[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, certificate is not valid for {TOKEN}")),
        "timeout": ConnectTimeoutError(TOKEN),
        "refused": MaxRetryError(None, "/version/", reason=NewConnectionError(None, f"Connection refused {TOKEN}")),
        "reset": ProtocolError("Connection aborted.", ConnectionResetError(104, TOKEN)),
    }[error]
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("shared.k8s.client._enforce_mock_real_gate", lambda *a: None)
    with patch("kubernetes.client.rest.RESTClientObject.request", side_effect=raised), \
            pytest.raises(ProvisioningUnavailable) as caught:
        cluster.probe(infra, policy_data)
    assert message in str(caught.value) and TOKEN not in str(caught.value)


class _Answer:
    def __init__(self, status, body):
        self.status, self.data = status, json.dumps(body).encode()


def test_probe_runs_over_the_transport_and_reads_the_reviews(monkeypatch):
    """The probe is plain Kubernetes REST through transport_for(): /version, then one
    SelfSubjectAccessReview per required grant, denied ones named."""
    from api.cloud_providers.byo import cluster, policy_data

    infra = _onboarded()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("shared.k8s.client._enforce_mock_real_gate", lambda *a: None)
    seen = []

    def request(self, method, url, query_params=None, headers=None, body=None, **_):
        seen.append((method, url.split(":6443", 1)[-1] if ":6443" in url else url, headers.get("Authorization"), body))
        if url.endswith("/version"):
            return _Answer(200, {"gitVersion": "v1.31.2"})
        attributes = body["spec"]["resourceAttributes"]
        denied = attributes["resource"] == "pods" and attributes.get("subresource") == "log"
        return _Answer(201, {"status": {"allowed": not denied}})

    with patch("kubernetes.client.rest.RESTClientObject.request", request):
        version, missing = cluster.probe(infra, policy_data)
    assert version == "v1.31.2" and missing == ["get pods/log"]
    assert seen[0][0:2] == ("GET", "/version")
    assert all(auth == f"Bearer {TOKEN}" for _, _, auth, _ in seen)
    assert {call[1] for call in seen[1:]} == {"/apis/authorization.k8s.io/v1/selfsubjectaccessreviews"}
    assert all(call[3]["spec"]["resourceAttributes"]["namespace"] == "launchpad" for call in seen[1:])


def test_direct_transport_returns_4xx_as_a_status_and_the_body(monkeypatch):
    from api.cloud_providers.byo.transport import (
        DirectTransport,
        connect_mode,
        transport_for,
    )
    from kubernetes.client.rest import ApiException

    infra = _onboarded()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("shared.k8s.client._enforce_mock_real_gate", lambda *a: None)
    assert connect_mode(infra) == "direct" and isinstance(transport_for(infra), DirectTransport)
    forbidden = ApiException(status=403, reason="Forbidden")
    forbidden.body = json.dumps({"kind": "Status", "code": 403, "message": "secrets is forbidden"}).encode()
    with patch("kubernetes.client.rest.RESTClientObject.request", side_effect=forbidden):
        status, body = transport_for(infra).request("GET", "/api/v1/namespaces/launchpad/secrets", {"limit": 10})
    assert status == 403 and body["message"] == "secrets is forbidden"


def test_unknown_connect_mode_is_refused():
    from api.cloud_providers.byo.transport import transport_for

    infra = _onboarded()
    infra.provider_identity = {**infra.provider_identity, "connect_mode": "carrier-pigeon"}
    with pytest.raises(ValueError, match="connect mode"):
        transport_for(infra)


def test_required_checks_cover_every_rule():
    from api.cloud_providers.byo import cluster, policy_data

    checks = cluster.required_checks(policy_data)
    assert ("apps", "deployments", "patch", None, None) in checks
    assert ("", "pods", "get", "log", None) in checks
    assert ("", "persistentvolumeclaims", "delete", None, None) in checks
    assert all(resource != "secrets" for _, resource, _, _, _ in checks)


def test_only_rbac_grant_is_deleting_its_own_service_account_by_name():
    from api.cloud_providers.byo import cluster, policy_data

    checks = cluster.required_checks(policy_data)
    access_kinds = {"serviceaccounts", "roles", "rolebindings", "clusterroles", "clusterrolebindings", "secrets"}
    granted = [check for check in checks if check[1] in access_kinds]
    assert granted == [("", "serviceaccounts", "delete", None, policy_data.names()["service_account"])]
    assert not any(verb in ("create", "patch", "update", "escalate", "bind", "impersonate") for _, _, verb, _, _ in granted)


# ── brokered access and registry_login ───────────────────────────────────────────

def _active(infra):
    from api.models.environment import Environment

    Environment.objects.filter(infrastructure=infra).update(
        status="ACTIVE", cluster_arn="https://k8s.acme.example:6443", ecr_repository_url="ghcr.io/acme/launchpad")


def _internal_get(path_view, **params):
    request = APIRequestFactory().get("/internal", params)
    return path_view(request)


def test_cluster_access_is_pinned_and_carries_the_token():
    from api.views.infrastructure_internal import infrastructure_cluster_access

    infra = _onboarded()
    _active(infra)
    response = _internal_get(infrastructure_cluster_access, infrastructure_id=str(infra.id))
    assert response.status_code == 200, response.data
    assert response.data["endpoint"] == f"https://{PUBLIC_IP}:6443"
    assert response.data["tls_server_name"] == "k8s.acme.example"
    assert response.data["token"] == TOKEN and response.data["ca_data"] == CA
    assert response["Cache-Control"] == "no-store"


def test_cluster_access_rechecks_the_address_on_every_mint(monkeypatch):
    from api.views.infrastructure_internal import infrastructure_cluster_access

    infra = _onboarded()
    _active(infra)
    monkeypatch.setattr("socket.getaddrinfo", _resolver("169.254.169.254"))
    response = _internal_get(infrastructure_cluster_access, infrastructure_id=str(infra.id))
    assert response.status_code == 409 and "refused" in response.data["error"]
    assert TOKEN not in json.dumps(response.data)


def test_registry_login_returns_the_sealed_push_credential():
    from api.views.infrastructure_internal import infrastructure_runtime_operation

    infra = _onboarded()
    _active(infra)
    request = APIRequestFactory().post(
        "/internal", {"infrastructure_id": str(infra.id), "operation": "registry_login", "params": {}}, format="json")
    response = infrastructure_runtime_operation(request)
    assert response.status_code == 200, response.data
    assert response.data["registry"] == "ghcr.io" and response.data["username"] == "acme-bot"
    assert response.data["password"] == REGISTRY_PASSWORD


def test_other_runtime_operations_are_not_found():
    from api.views.infrastructure_internal import infrastructure_runtime_operation

    infra = _onboarded()
    _active(infra)
    request = APIRequestFactory().post(
        "/internal", {"infrastructure_id": str(infra.id), "operation": "deploy", "params": {}}, format="json")
    assert infrastructure_runtime_operation(request).status_code == 404


def test_registry_login_without_a_registry_says_how_to_add_one():
    from api.views.infrastructure_internal import infrastructure_runtime_operation

    infra, token = _infra()
    assert _post(infra, token, identity=_identity(registry=None), credentials={"token": TOKEN}).status_code == 202
    _active(infra)
    request = APIRequestFactory().post(
        "/internal", {"infrastructure_id": str(infra.id), "operation": "registry_login", "params": {}}, format="json")
    response = infrastructure_runtime_operation(request)
    assert response.status_code == 409 and "LAUNCHPAD_REGISTRY" in response.data["error"]


def test_demo_simulation_goes_active_with_cluster_outputs(settings, monkeypatch):
    from api.models.environment import Environment
    from api.services.terraform_worker import TerraformWorker

    settings.DEMO_MODE = True
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: True)
    monkeypatch.setattr("api.views.aws_availability.is_dev_mode", lambda mode: True)
    monkeypatch.setattr("api.services.terraform_worker.MOCK_PROVISION_DELAY_SECONDS", 0, raising=False)
    infra, token = _infra(is_mock=True)
    assert _post(infra, token, identity=_identity(server="https://prod-eu.k8s.mock.invalid", ca_data="",
                                                  registry=None), credentials={}, mock=True).status_code == 202
    TerraformWorker.provision(str(infra.id))
    env = Environment.objects.get(infrastructure=infra)
    assert env.status == "ACTIVE"
    assert env.cluster_arn == "https://prod-eu.k8s.mock.invalid"
    assert env.alb_dns.endswith(".ingress.mock.invalid")
    assert "nothing is created in your cluster" in env.logs


# ── discovery scope (v3) ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("flag,scope", [(None, "namespace"), (False, "namespace"), (True, "cluster")])
def test_identity_records_the_discovery_scope(flag, scope):
    from api.cloud_providers.registry import adapter_for

    identity = _identity()
    if flag is not None:
        identity["discovery"] = flag
    public, _secret = adapter_for("byo").validate_identity("prod-eu", identity, _credentials(), is_mock=True)
    assert public["discovery_scope"] == scope


def test_identity_refuses_a_non_boolean_discovery_flag():
    from api.cloud_providers.adapters.base import IdentityError
    from api.cloud_providers.registry import adapter_for

    with pytest.raises(IdentityError):
        adapter_for("byo").validate_identity("prod-eu", {**_identity(), "discovery": "yes please"}, _credentials(), is_mock=True)


@pytest.mark.django_db
def test_policy_refresh_updates_the_discovery_scope():
    from api.cloud_providers.registry import adapter_for

    infra, _token = _infra()
    adapter = adapter_for("byo")
    assert adapter.discovery_scope(infra) == "namespace"
    adapter.apply_policy_refresh(infra, {"discovery": True, "policy_version": 3})
    infra.refresh_from_db()
    assert infra.provider_identity["discovery_scope"] == "cluster"
    adapter.apply_policy_refresh(infra, {"policy_version": 3})
    infra.refresh_from_db()
    assert infra.provider_identity["discovery_scope"] == "cluster", "a payload without the key changes nothing"
    adapter.apply_policy_refresh(infra, {"discovery": False})
    infra.refresh_from_db()
    assert adapter.discovery_scope(infra) == "namespace"


# ── exposure, base domain, node address ─────────────────────────────────────────

@pytest.mark.parametrize("identity,expected", [
    ({}, {"exposure": "ingress"}),
    ({"exposure": "nodeport", "node_address": "10.0.0.7"}, {"exposure": "nodeport", "node_address": "10.0.0.7"}),
    ({"exposure": "loadbalancer"}, {"exposure": "loadbalancer"}),
    ({"base_domain": "Apps.Acme.Example"}, {"exposure": "ingress", "base_domain": "apps.acme.example"}),
])
def test_exposure_choices_are_recorded_on_the_identity(identity, expected):
    infra, token = _infra()
    response = _post(infra, token, identity=_identity(**identity))
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    for key, value in expected.items():
        assert infra.provider_identity[key] == value


@pytest.mark.parametrize("identity,error", [
    ({"exposure": "sidedoor"}, "exposure must be one of"),
    ({"exposure": "nodeport"}, "node_address is required"),
    ({"exposure": "loadbalancer", "base_domain": "apps.acme.example"}, "base_domain"),
    ({"base_domain": "not a domain"}, "base_domain"),
    ({"exposure": "nodeport", "node_address": "10.0.0.7; rm -rf"}, "node_address"),
])
def test_bad_exposure_choices_are_rejected_without_burning_the_token(identity, error):
    infra, token = _infra()
    response = _post(infra, token, identity=_identity(**identity))
    assert response.status_code == 400 and error in response.data["error"], response.data
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


# ── reconnect: Show setup command after onboarding ─────────────────────────────

def _reissue(infra):
    from api.services.infrastructure import InfrastructureService

    return InfrastructureService().reissue_onboarding_token(user_id=infra.user_id, infra_id=infra.id)


def test_reissue_after_onboarding_reconnects_the_same_cluster_in_place(_env):
    infra = _onboarded()
    first_credential, first_hash = infra.provider_credential, infra.onboarding_token_hash

    reissued = _reissue(infra)
    token = reissued["onboarding_token"]
    infra.refresh_from_db()
    assert token and infra.onboarding_token_hash != first_hash and infra.onboarding_token_used_at is None
    assert infra.is_cloud_authenticated, "a reissue does not disconnect the cluster"

    response = _post(
        infra, token,
        identity=_identity(ingress_namespace="kube-system", registry="123456789012.dkr.ecr.us-east-2.amazonaws.com/lp"),
        credentials=_credentials(token=TOKEN[::-1], registry_username="AWS", registry_password="x" * 4300),
    )
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.is_cloud_authenticated and infra.onboarding_token_used_at is not None
    assert infra.provider_identity["ingress_namespace"] == "kube-system"
    assert infra.provider_identity["registry"] == "123456789012.dkr.ecr.us-east-2.amazonaws.com/lp"
    assert infra.provider_identity["cluster_uid"] == CLUSTER_UID
    assert infra.provider_credential.startswith("enc:v1:") and infra.provider_credential != first_credential
    assert _env.enqueue_provision.call_count == 2, "the connection check runs again"

    assert _post(infra, token).status_code == 403, "the reissued token is single-use"
    infra.refresh_from_db()
    assert infra.provider_identity["ingress_namespace"] == "kube-system", "a replayed token changes nothing"


def test_reconnect_from_a_different_cluster_is_refused_without_burning_the_token(_env):
    infra = _onboarded()
    before = dict(infra.provider_identity)
    token = _reissue(infra)["onboarding_token"]

    response = _post(infra, token, identity=_identity(cluster_uid=str(uuid.uuid4())))
    assert response.status_code == 409, response.data
    assert "different cluster" in response.data["error"]
    infra.refresh_from_db()
    assert infra.provider_identity == before and infra.is_cloud_authenticated
    assert infra.onboarding_token_used_at is None, "the token survives a refused attempt"
    assert _env.enqueue_provision.call_count == 1

    assert _post(infra, token).status_code == 202, "the same cluster is then accepted with that token"


def test_reissue_invalidates_the_previous_unused_token():
    infra, first = _infra()
    second = _reissue(infra)["onboarding_token"]
    assert _post(infra, first).status_code == 403
    assert _post(infra, second).status_code == 202


def test_reissue_stays_refused_after_onboarding_for_providers_that_cannot_reconnect():
    from api.cloud_providers.adapters.base import CloudProviderAdapter
    from api.cloud_providers.registry import adapter_for

    assert CloudProviderAdapter.reconnectable is False
    assert adapter_for("byo").reconnectable is True
    for provider in ("aws", "gcp", "azure"):
        assert adapter_for(provider).reconnectable is False, provider


def test_failed_recheck_of_a_once_active_cluster_is_error_not_active(monkeypatch):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.models.environment import Environment
    from api.services.terraform_worker import TerraformWorker

    infra = _onboarded()
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    with patch("api.cloud_providers.byo.cluster.probe", return_value=("v1.31.2", [])):
        TerraformWorker.provision(str(infra.id))
    env = Environment.objects.get(infrastructure=infra)
    assert env.status == "ACTIVE" and env.first_activated_at is not None

    from api.services import provisioning_messages as msg

    rejected = msg.BYO_TOKEN_REJECTED
    with patch("api.cloud_providers.byo.cluster.probe", side_effect=ProvisioningUnavailable(rejected)):
        TerraformWorker.provision(str(infra.id))
    env.refresh_from_db()
    assert env.status == "ERROR", "an unreachable cluster must not look ACTIVE in the list"
    assert env.error_message == rejected
    assert "Connected to Kubernetes v1.31.2" in env.logs and "[FAILED CHECK]" in env.logs


def test_reconnect_replaces_the_identity_wholesale_so_an_omitted_registry_is_dropped(_env):
    """The dashboard's reconnect command therefore carries every recorded setting (frontend unit test
    lib/byo-reconnect-command.test.ts); the server keeps exactly what the script reports."""
    infra = _onboarded()
    assert infra.provider_identity["registry"] == "ghcr.io/acme/launchpad"
    token = _reissue(infra)["onboarding_token"]
    identity = _identity(registry=None)
    credentials = {"token": TOKEN}
    assert _post(infra, token, identity=identity, credentials=credentials).status_code == 202
    infra.refresh_from_db()
    assert "registry" not in infra.provider_identity
