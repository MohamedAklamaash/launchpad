"""Bring-your-own Kubernetes on the application side: the byo_k8s target reads its ingress class,
namespace and ingress-controller namespace from the onboarding identity, deploys every app into
that one namespace without creating, quota-limiting or deleting it, pulls with the registry
secret, and is reached only through the broker (endpoint pinned, TLS server name kept)."""
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import kubernetes.client as k8s_client
import pytest

from api.k8s.targets import ClusterTarget, K8sTargetUnavailable
from api.tests.test_k8s_deployer_golden import FakeK8sApi

pytestmark = pytest.mark.django_db

IDENTITY = {
    "server": "https://k8s.acme.example:6443", "namespace": "launchpad", "service_account": "launchpad-deployer",
    "ingress_class": "traefik", "ingress_namespace": "kube-ingress", "cluster_uid": str(uuid.uuid4()),
    "registry": "ghcr.io/acme/launchpad", "ca_data": "Q0E=",
}


def _infra(**identity):
    return SimpleNamespace(id=uuid.uuid4(), compute_type="byo_k8s", cloud_provider="byo", is_mock=False,
                           provider_identity={**IDENTITY, **identity})


def test_target_reads_class_namespace_and_admitted_namespaces_from_the_identity():
    target = ClusterTarget("byo_k8s", None, _infra(), None)
    assert target.ingress_class_name == "traefik"
    assert target.owns_namespace is False
    assert target.namespace_for("orders") == "launchpad"
    assert target.admitted_namespaces() == ["kube-ingress"]
    assert target.image_pull_secrets == ["launchpad-registry"]
    assert target.admitted_cidrs() == []
    assert target.access.needs_platform_session is False


def test_missing_identity_fields_refuse_readably():
    target = ClusterTarget("byo_k8s", None, _infra(ingress_class=None, namespace=""), None)
    with pytest.raises(K8sTargetUnavailable, match="ingress class"):
        _ = target.ingress_class_name
    with pytest.raises(K8sTargetUnavailable, match="namespace"):
        target.namespace_for("orders")
    assert ClusterTarget("byo_k8s", None, _infra(ingress_namespace=None), None).admitted_namespaces() == []


def test_per_app_targets_are_unchanged():
    eks = ClusterTarget("kubeconfig", None, _infra(), None)
    assert eks.owns_namespace is True and eks.namespace_for("orders") == "app-orders"
    assert eks.ingress_class_name == "nginx" and eks.image_pull_secrets == []


@pytest.fixture
def byo_app(schema_db):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.io", user_name="k")
    infra = Infrastructure.objects.create(
        user=user, name="byo", cloud_provider="byo", compute_type="byo_k8s", max_cpu=4.0, max_memory=8.0,
        is_mock=False, code="prod-eu", is_cloud_authenticated=True, provider_identity=IDENTITY,
    )
    environment = Environment.objects.create(
        infrastructure=infra, status="ACTIVE", cluster_arn=IDENTITY["server"], ecr_repository_url=IDENTITY["registry"],
    )
    app = Application.objects.create(
        user=user, infrastructure=infra, name="orders", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="a" * 16, port=8080, alloted_cpu=0.25, alloted_memory=0.5,
    )
    return app, environment


@pytest.fixture
def cluster(monkeypatch):
    log, configs = [], []

    class FakeApiClient:
        def __init__(self, configuration):
            configs.append(configuration)

        def close(self):
            log.append(["closed"])

    class Networking(FakeK8sApi):
        def read_namespaced_ingress(self, name, namespace):
            return k8s_client.V1Ingress(status=k8s_client.V1IngressStatus(
                load_balancer=k8s_client.V1IngressLoadBalancerStatus(
                    ingress=[k8s_client.V1IngressLoadBalancerIngress(ip="203.0.113.50")])))

    monkeypatch.setattr("kubernetes.client.ApiClient", FakeApiClient)
    monkeypatch.setattr(k8s_client, "CoreV1Api", lambda _c: FakeK8sApi("CoreV1Api", log))
    monkeypatch.setattr(k8s_client, "AppsV1Api", lambda _c: FakeK8sApi("AppsV1Api", log))
    monkeypatch.setattr(k8s_client, "NetworkingV1Api", lambda _c: Networking("NetworkingV1Api", log))
    monkeypatch.setattr("time.sleep", lambda *_a: None)
    monkeypatch.setattr("api.k8s.cluster_access_client.fetch_cluster_access", lambda infra_id: {
        "endpoint": "https://203.0.113.10:6443", "tls_server_name": "k8s.acme.example", "ca_data": "Q0E=",
        "token": "sa-token", "expires_at": 4102444800,
    })
    return log, configs


def _calls(log, method):
    return [call[3] for call in log if len(call) > 2 and call[2] == method]


def test_deploy_into_the_fixed_namespace_without_cluster_scope(byo_app, cluster):
    from api.k8s.deployer import K8sDeployer

    app, environment = byo_app
    log, configs = cluster
    refs = K8sDeployer(None, app, environment).deploy("ghcr.io/acme/launchpad:orders-abc", [])

    assert configs[0].host == "https://203.0.113.10:6443"
    assert configs[0].tls_server_name == "k8s.acme.example" and configs[0].verify_ssl is True
    assert not _calls(log, "create_namespace") and not _calls(log, "create_namespaced_resource_quota")
    assert not _calls(log, "create_namespaced_limit_range")
    namespaces = {args[0] for method in ("create_namespaced_deployment", "create_namespaced_service",
                                         "create_namespaced_ingress", "create_namespaced_config_map",
                                         "create_namespaced_network_policy") for args in _calls(log, method)}
    assert namespaces == {"launchpad"}
    policies = {args[1]["metadata"]["name"]: args[1] for args in _calls(log, "create_namespaced_network_policy")}
    assert set(policies) == {"default-deny-ingress", "orders-allow-serving", "allow-egress"}
    peers = policies["orders-allow-serving"]["spec"]["ingress"][0]["from"]
    assert {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-ingress"}}} in peers
    deployment = _calls(log, "create_namespaced_deployment")[0][1]
    assert deployment["spec"]["template"]["spec"]["imagePullSecrets"] == [{"name": "launchpad-registry"}]
    ingress = _calls(log, "create_namespaced_ingress")[0][1]
    assert ingress["spec"]["ingressClassName"] == "traefik"
    assert refs == {
        "runtime": "kubernetes", "namespace": "launchpad", "configmap": "orders-nginx", "deployment": "orders",
        "service": "orders", "ingress": "orders", "host_ingress": "orders-host", "namespace_owned": False,
        "networkpolicy": "orders-allow-serving", "public_address": "203.0.113.50", "public_url": "http://203.0.113.50/orders",
    }


def test_delete_removes_the_app_but_never_the_namespace(byo_app, cluster):
    from api.k8s.deployer import delete_runtime_resources

    app, environment = byo_app
    log, _ = cluster
    refs = {"runtime": "kubernetes", "namespace": "launchpad", "configmap": "orders-nginx", "deployment": "orders",
            "service": "orders", "ingress": "orders", "host_ingress": "orders-host", "namespace_owned": False,
            "networkpolicy": "orders-allow-serving"}
    delete_runtime_resources(None, app.infrastructure, environment, refs)
    deleted = [(call[2], call[3][0]) for call in log if len(call) > 2 and call[2].startswith("delete_")]
    assert ("delete_namespace", "launchpad") not in deleted and not _calls(log, "delete_namespace")
    assert ("delete_namespaced_network_policy", "orders-allow-serving") in deleted
    assert ("delete_namespaced_deployment", "orders") in deleted


def test_cleanup_service_needs_no_aws_session(byo_app, cluster, monkeypatch):
    from api.services.application_cleanup_service import ApplicationCleanupService

    app, _ = byo_app
    app.runtime_refs = {"runtime": "kubernetes", "namespace": "launchpad", "deployment": "orders",
                        "namespace_owned": False}
    session = MagicMock(side_effect=AssertionError("no AWS session for a brokered cluster"))
    monkeypatch.setattr("api.services.application_cleanup_service.create_boto3_session", session)
    ApplicationCleanupService().cleanup_application(app)
    session.assert_not_called()


def test_real_byo_infrastructures_get_the_brokered_runtime_when_opted_in(byo_app, monkeypatch, settings):
    from api.runtimes import registry
    from api.runtimes.byo import ByoKubernetesDemoRuntime
    from api.runtimes.kubernetes import BrokeredKubernetesRuntime

    app, _ = byo_app
    monkeypatch.setattr(registry, "is_dev_mode", lambda mode: False)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    with pytest.raises(registry.PreviewRuntimeUnavailable):
        registry.select_runtime(app)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    assert isinstance(registry.select_runtime(app), BrokeredKubernetesRuntime)
    app.infrastructure.is_mock = True
    monkeypatch.setattr(registry, "is_dev_mode", lambda mode: True)
    assert isinstance(registry.select_runtime(app), ByoKubernetesDemoRuntime)


def test_brokered_runtime_deploys_the_built_image_and_records_it(byo_app, monkeypatch):
    from api.runtimes.kubernetes import BrokeredKubernetesRuntime

    app, _ = byo_app
    deployed = {}

    class Deployer:
        def __init__(self, session, application, environment):
            assert session is None
            deployed["app"] = application.name

        def deploy(self, image, created):
            deployed["image"] = image
            return {"public_address": "203.0.113.50"}

    monkeypatch.setattr("api.runtimes.kubernetes.K8sDeployer", Deployer)
    service = MagicMock()
    service._start_platform_build.return_value = SimpleNamespace(build_id="b1", sha="c" * 40)
    service._wait_for_platform_build.return_value = SimpleNamespace(resolved_sha="c" * 40,
                                                                    image_digest="sha256:" + "d" * 64)
    service._pinned_image_tag.return_value = "orders-" + "c" * 40
    url = BrokeredKubernetesRuntime().deploy(service, app)
    assert url == "http://203.0.113.50/orders"
    assert deployed["image"] == "ghcr.io/acme/launchpad@sha256:" + "d" * 64
    app.refresh_from_db()
    assert app.status == "ACTIVE" and app.deployment_url == url
    assert service._record_deployment.call_args.kwargs["status"] == "SUCCEEDED"


def test_brokered_runtime_without_a_registry_fails_readably(byo_app):
    from api.models.environment import Environment
    from api.runtimes.kubernetes import BrokeredKubernetesRuntime

    app, environment = byo_app
    Environment.objects.filter(id=environment.id).update(ecr_repository_url=None)
    with pytest.raises(ValueError, match="LAUNCHPAD_REGISTRY"):
        BrokeredKubernetesRuntime().deploy(MagicMock(), app)
    app.refresh_from_db()
    assert app.status == "FAILED"


@pytest.mark.parametrize("endpoint", ["https://169.254.169.254", "https://10.0.0.1:6443", "https://127.0.0.1"])
def test_access_client_refuses_an_internal_endpoint(monkeypatch, endpoint):
    from api.k8s import cluster_access_client

    response = MagicMock(status_code=200)
    response.json.return_value = {"endpoint": endpoint, "ca_data": "Q0E=", "token": "t", "expires_at": 1}
    monkeypatch.setattr("shared.resilience.http_client.ResilientHttpClient.get", lambda self, *a, **k: response)
    monkeypatch.delenv("LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS", raising=False)
    with pytest.raises(cluster_access_client.ClusterAccessError, match="will not dial"):
        cluster_access_client.fetch_cluster_access(uuid.uuid4())


def test_access_client_keeps_the_tls_server_name(monkeypatch):
    from api.k8s import cluster_access_client

    response = MagicMock(status_code=200)
    response.json.return_value = {"endpoint": "https://203.0.113.10:6443", "ca_data": "Q0E=", "token": "t",
                                  "expires_at": 1, "tls_server_name": "k8s.acme.example", "extra": "dropped"}
    monkeypatch.setattr("shared.resilience.http_client.ResilientHttpClient.get", lambda self, *a, **k: response)
    access = cluster_access_client.fetch_cluster_access(uuid.uuid4())
    assert access == {"endpoint": "https://203.0.113.10:6443", "ca_data": "Q0E=", "token": "t", "expires_at": 1,
                      "tls_server_name": "k8s.acme.example"}


def test_real_kubernetes_client_gets_socket_timeouts():
    from shared.k8s import client

    api_client = k8s_client.ApiClient(k8s_client.Configuration())
    client._bound_timeouts(api_client)
    timeout = api_client.rest_client.pool_manager.connection_pool_kw["timeout"]
    assert timeout.connect_timeout == client.CONNECT_TIMEOUT_SECONDS
    assert timeout.read_timeout == client.READ_TIMEOUT_SECONDS


def test_service_account_tokens_are_redacted_from_logs():
    import logging

    from shared.k8s.client import TokenRedactionFilter

    record = logging.LogRecord("x", logging.INFO, "f", 1, "Authorization: Bearer %s", (
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJzeXN0ZW0ifQ.c2lnbmF0dXJl",), None)
    TokenRedactionFilter().filter(record)
    assert "eyJ" not in record.getMessage() and "[REDACTED]" in record.getMessage()


def test_the_kubernetes_client_never_follows_a_redirect(monkeypatch):
    """A customer-run API server answering 302 must not steer Launchpad to another address."""
    import base64
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from kubernetes.client.rest import ApiException
    from shared.k8s import client
    from urllib3.exceptions import MaxRetryError

    hits = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"gitVersion": "internal-secret"}')

        def log_message(self, *_a):
            pass

    target = HTTPServer(("127.0.0.1", 0), Target)

    class Redirector(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/latest/meta-data/")
            self.end_headers()

        def log_message(self, *_a):
            pass

    redirector = HTTPServer(("127.0.0.1", 0), Redirector)
    for server in (target, redirector):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(client, "_enforce_mock_real_gate", lambda *a: None)
    try:
        with client.k8s_api_client(SimpleNamespace(is_mock=False), "prod",
                                   endpoint=f"http://127.0.0.1:{redirector.server_port}",
                                   ca_data=base64.b64encode(b"unused").decode(), token="t") as api, \
                pytest.raises((MaxRetryError, ApiException)):
            k8s_client.VersionApi(api).get_code()
    finally:
        target.shutdown()
        redirector.shutdown()
    assert hits == []


@pytest.fixture
def opted_in(settings, monkeypatch):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"byo"})
    monkeypatch.setattr("api.runtimes.registry.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("shared.k8s.client.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("api.k8s.deployer.is_dev_mode", lambda mode: False)


def test_the_real_runtime_has_every_operation_the_services_dispatch(byo_app, opted_in):
    """runtime_logs_service, app_metrics_service and application_sleep_service call these on
    real_runtime_for(infra) before any Kubernetes code runs; a missing one is an AttributeError in prod."""
    from api.runtimes.registry import real_runtime_for

    app, _ = byo_app
    runtime = real_runtime_for(app.infrastructure)
    for operation in ("deploy", "rollback", "logs", "metrics", "sleep", "wake"):
        assert callable(getattr(runtime, operation, None)), operation


def test_sleep_scales_the_deployment_to_zero_and_wake_restores_it(byo_app, cluster, opted_in):
    from api.runtimes.kubernetes import BrokeredKubernetesRuntime
    from api.services.application_sleep_service import ApplicationSleepService

    app, environment = byo_app
    log, _ = cluster
    app.status, app.runtime_refs, app.service_arn = "ACTIVE", {"namespace": "launchpad", "deployment": "orders"}, None
    app.save()
    # A cluster connected without a registry can still be operated; only deploys need one.
    environment.ecr_repository_url = None
    environment.save(update_fields=["ecr_repository_url"])

    ApplicationSleepService().sleep_application(app)
    app.refresh_from_db()
    assert app.status == "SLEEPING" and app.is_sleeping and app.desired_count == 1
    patches = [c for c in log if len(c) > 2 and c[2] == "patch_namespaced_deployment"]
    assert patches[-1][3][:2] == ["orders", "launchpad"] and patches[-1][3][2] == {"spec": {"replicas": 0}}

    app.desired_count = 3
    app.save()
    ApplicationSleepService().wake_application(app)
    app.refresh_from_db()
    assert app.status == "ACTIVE" and not app.is_sleeping
    patches = [c for c in log if len(c) > 2 and c[2] == "patch_namespaced_deployment"]
    assert patches[-1][3][2] == {"spec": {"replicas": 3}}
    assert isinstance(BrokeredKubernetesRuntime(), BrokeredKubernetesRuntime)


def test_logs_read_the_pods_of_the_app_namespace(byo_app, cluster, opted_in, monkeypatch):
    from api.runtimes.kubernetes import BrokeredKubernetesRuntime

    app, _ = byo_app
    log, _ = cluster

    class Core(FakeK8sApi):
        def list_namespaced_pod(self, namespace, **kwargs):
            self.log.append(["k8s", self.name, "list_namespaced_pod", [namespace], kwargs])
            return k8s_client.V1PodList(items=[])

    monkeypatch.setattr(k8s_client, "CoreV1Api", lambda _c: Core("CoreV1Api", log))
    result = BrokeredKubernetesRuntime().logs(app, container="app", minutes=15)
    assert result.container == "app" and result.compute_type == "byo_k8s" and result.events == []
    listed = [c for c in log if len(c) > 2 and c[2] == "list_namespaced_pod"]
    assert listed and listed[0][3] == ["launchpad"] and listed[0][4]["label_selector"] == "app=orders"


@pytest.mark.parametrize("status,reason", [(404, "metrics_server_not_installed"), (403, "role_missing_metrics_grant")])
def test_metrics_say_why_when_metrics_server_is_absent_or_forbidden(byo_app, cluster, opted_in, monkeypatch, status, reason):
    from datetime import UTC, datetime, timedelta

    from kubernetes.client.rest import ApiException

    from api.runtimes.kubernetes import BrokeredKubernetesRuntime

    app, _ = byo_app

    class Custom:
        def list_namespaced_custom_object(self, *a, **k):
            raise ApiException(status=status)

    monkeypatch.setattr(k8s_client, "CustomObjectsApi", lambda _c: Custom())
    end = datetime.now(UTC)
    result = BrokeredKubernetesRuntime().metrics(app, time_range="1h", start=end - timedelta(hours=1), end=end, period=60)
    assert result.unavailable["cpu_percent"] == reason and result.unavailable["memory_percent"] == reason
    assert result.unavailable["request_count"] == "not_reported_by_cluster"
    assert result.series["cpu_percent"] == []


def test_metrics_report_pod_usage_relative_to_the_app_limits(byo_app, cluster, opted_in, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from api.runtimes.kubernetes import (
        BrokeredKubernetesRuntime,
        parse_cpu_cores,
        parse_memory_bytes,
    )

    app, _ = byo_app  # 0.25 cpu, 0.5 GiB
    seen = {}

    class Custom:
        def list_namespaced_custom_object(self, group, version, namespace, plural, **kwargs):
            seen.update(group=group, version=version, namespace=namespace, plural=plural, **kwargs)
            return {"items": [{"containers": [
                {"name": "orders-app", "usage": {"cpu": "125m", "memory": "256Mi"}},
                {"name": "orders-nginx", "usage": {"cpu": "900m", "memory": "900Mi"}},
            ]}]}

    monkeypatch.setattr(k8s_client, "CustomObjectsApi", lambda _c: Custom())
    end = datetime.now(UTC)
    result = BrokeredKubernetesRuntime().metrics(app, time_range="1h", start=end - timedelta(hours=1), end=end, period=60)
    assert seen == {"group": "metrics.k8s.io", "version": "v1beta1", "namespace": "launchpad", "plural": "pods",
                    "label_selector": "app=orders"}
    assert result.series["cpu_percent"][0]["v"] == 50.0 and result.series["memory_percent"][0]["v"] == 50.0
    assert "cpu_percent" not in result.unavailable
    assert parse_cpu_cores("250000000n") == 0.25 and parse_memory_bytes("1Gi") == 2**30 and parse_cpu_cores("bad") == 0.0


# ── agent mode: a cluster Launchpad cannot dial ────────────────────────────────────

def test_agent_mode_target_uses_the_relay_and_no_platform_session():
    from api.k8s.targets import AgentAccess, BrokeredAccess, needs_platform_session

    agent_infra = _infra(connect_mode="agent", server="https://10.0.0.5:6443")
    assert isinstance(ClusterTarget("byo_k8s", None, agent_infra, None).access, AgentAccess)
    assert needs_platform_session(agent_infra) is False
    direct = ClusterTarget("byo_k8s", None, _infra(connect_mode="direct"), None).access
    assert type(direct) is BrokeredAccess
    assert type(ClusterTarget("byo_k8s", None, _infra(), None).access) is BrokeredAccess, "absent mode is direct"


@pytest.fixture
def relay(settings, monkeypatch):
    """A stand-in for infrastructure-service's agent-relay endpoint, recording every relayed call."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    calls = []
    answers = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.headers.get("X-INTERNAL-TOKEN"), self.path, payload))
            status, body = answers.get((payload["method"], payload["path"]), (200, {}))
            if status is None:
                self.send_response(409)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": body}).encode())
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": status, "body": body}).encode())

        def log_message(self, *_a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings.INFRASTRUCTURE_SERVICE_URL = f"http://127.0.0.1:{server.server_port}"
    settings.INTERNAL_AUTH_TOKEN = "internal-token"
    monkeypatch.setattr("shared.k8s.client.is_dev_mode", lambda mode: False)
    yield calls, answers
    server.shutdown()


def test_relay_client_turns_kubernetes_calls_into_relay_requests(relay):
    from kubernetes.client.rest import ApiException

    from api.k8s.targets import ClusterTarget

    calls, answers = relay
    answers[("GET", "/apis/apps/v1/namespaces/launchpad/deployments/orders")] = (200, {
        "kind": "Deployment", "metadata": {"name": "orders", "generation": 1},
        "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "orders"}}, "template": {"metadata": {"labels": {"app": "orders"}}}},
        "status": {"observedGeneration": 1, "updatedReplicas": 1, "replicas": 1, "availableReplicas": 1},
    })
    answers[("GET", "/api/v1/namespaces/launchpad/secrets")] = (403, {"kind": "Status", "code": 403, "reason": "Forbidden"})
    answers[("PATCH", "/apis/apps/v1/namespaces/launchpad/deployments/orders")] = (200, {"kind": "Deployment"})
    target = ClusterTarget("byo_k8s", None, _infra(connect_mode="agent", server="https://10.0.0.5:6443"), None)
    with target.connect(target.prepare()) as apis:
        deployment = apis.apps.read_namespaced_deployment("orders", "launchpad")
        assert deployment.status.available_replicas == 1
        apis.apps.patch_namespaced_deployment("orders", "launchpad", {"spec": {"replicas": 0}})
        with pytest.raises(ApiException) as denied:
            apis.core.list_namespaced_secret("launchpad", limit=5)
    assert denied.value.status == 403
    assert all(token == "internal-token" and path == "/api/v1/internal/infrastructures/agent-relay/" for token, path, _ in calls)
    methods = [(c["method"], c["path"], c["params"], c["body"]) for _, _, c in calls]
    assert methods[0] == ("GET", "/apis/apps/v1/namespaces/launchpad/deployments/orders", {}, None)
    assert methods[1][0:2] == ("PATCH", "/apis/apps/v1/namespaces/launchpad/deployments/orders") and methods[1][3] == {"spec": {"replicas": 0}}
    assert methods[2] == ("GET", "/api/v1/namespaces/launchpad/secrets", {"limit": "5"}, None)
    assert all(str(c["infrastructure_id"]) == str(target.infrastructure.id) for _, _, c in calls)


def test_relay_refusals_surface_as_a_readable_error_not_a_kubernetes_status(relay):
    from api.k8s.agent_relay_client import AgentRelayError
    from api.k8s.targets import ClusterTarget

    _calls, answers = relay
    answers[("GET", "/api/v1/namespaces")] = (None, "The Launchpad agent in your cluster refused a command: refused: cluster-wide writes")
    target = ClusterTarget("byo_k8s", None, _infra(connect_mode="agent", server="https://10.0.0.5:6443"), None)
    with target.connect(target.prepare()) as apis, pytest.raises(AgentRelayError, match="refused a command"):
        apis.core.list_namespace()


# ── exposure, base domain, replicas, probes: target data from the onboarding identity ──────

def test_exposure_and_base_domain_come_from_the_identity():
    from api.k8s.targets import ClusterTarget

    default = ClusterTarget("byo_k8s", None, _infra(), None)
    assert default.service_type == "ClusterIP" and default.uses_ingress and default.app_hostname("orders") is None
    assert default.public_url("orders", "203.0.113.50") == "http://203.0.113.50/orders"
    assert default.app_probes is True

    nodeport = ClusterTarget("byo_k8s", None, _infra(exposure="nodeport", node_address="10.0.0.7"), None)
    assert nodeport.service_type == "NodePort" and not nodeport.uses_ingress
    assert nodeport.public_url("orders", "10.0.0.7:31234") == "http://10.0.0.7:31234/orders"

    lb = ClusterTarget("byo_k8s", None, _infra(exposure="loadbalancer"), None)
    assert lb.service_type == "LoadBalancer" and not lb.uses_ingress

    hosted = ClusterTarget("byo_k8s", None, _infra(base_domain="apps.acme.example"), None)
    assert hosted.uses_ingress and hosted.app_hostname("orders") == "orders.apps.acme.example"
    assert hosted.public_url("orders", "203.0.113.50") == "http://orders.apps.acme.example/"

    eks = ClusterTarget("eks", None, SimpleNamespace(id=uuid.uuid4(), compute_type="eks", cloud_provider="aws",
                                                     is_mock=False, provider_identity=None),
                        SimpleNamespace(cluster_arn="arn:aws:eks:us-east-1:1:cluster/c"))
    assert eks.service_type == "ClusterIP" and eks.app_probes is False, "EKS manifests stay as their goldens"


def test_nodeport_exposure_skips_the_ingress_and_builds_the_url_from_the_node(byo_app, cluster, monkeypatch):
    from api.k8s.deployer import K8sDeployer
    from api.models.infrastructure import Infrastructure

    app, environment = byo_app
    log, _ = cluster
    Infrastructure.objects.filter(id=app.infrastructure_id).update(
        provider_identity={**IDENTITY, "exposure": "nodeport", "node_address": "10.0.0.7"})
    app.refresh_from_db()

    class Core(FakeK8sApi):
        def read_namespaced_service(self, name, namespace):
            self.log.append(["k8s", self.name, "read_namespaced_service", [name, namespace], {}])
            return k8s_client.V1Service(spec=k8s_client.V1ServiceSpec(ports=[k8s_client.V1ServicePort(port=80, node_port=31234)]))

    monkeypatch.setattr(k8s_client, "CoreV1Api", lambda _c: Core("CoreV1Api", log))
    refs = K8sDeployer(None, app, environment).deploy("ghcr.io/acme/launchpad:orders-abc", [])
    assert refs["public_url"] == "http://10.0.0.7:31234/orders" and refs["public_address"] == "10.0.0.7:31234"
    assert not [c for c in log if len(c) > 2 and c[2] == "create_namespaced_ingress"], "no Ingress without an ingress controller"
    service = next(c for c in log if len(c) > 2 and c[2] == "create_namespaced_service")[3][1]
    assert service["spec"]["type"] == "NodePort"


def test_base_domain_adds_a_host_ingress_and_the_url_is_the_host(byo_app, cluster):
    from api.k8s.deployer import K8sDeployer
    from api.models.infrastructure import Infrastructure

    app, environment = byo_app
    log, _ = cluster
    Infrastructure.objects.filter(id=app.infrastructure_id).update(
        provider_identity={**IDENTITY, "base_domain": "apps.acme.example"})
    app.refresh_from_db()
    app.desired_count = 2
    app.save(update_fields=["desired_count"])
    refs = K8sDeployer(None, app, environment).deploy("ghcr.io/acme/launchpad:orders-abc", [])
    assert refs["public_url"] == "http://orders.apps.acme.example/"
    ingresses = [c[3][1] for c in log if len(c) > 2 and c[2] == "create_namespaced_ingress"]
    assert [i["metadata"]["name"] for i in ingresses] == ["orders", "orders-host"]
    assert ingresses[1]["spec"]["rules"][0]["host"] == "orders.apps.acme.example"
    deployment = next(c for c in log if len(c) > 2 and c[2] == "create_namespaced_deployment")[3][1]
    assert deployment["spec"]["replicas"] == 2, "replicas follow desired_count"
    app_container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert app_container["readinessProbe"]["tcpSocket"]["port"] == 8080
    assert app_container["livenessProbe"]["tcpSocket"]["port"] == 8080
    app.refresh_from_db()
    assert app.host_route_applied is True
