"""Cluster targets: the data drives the deployer, every Kubernetes compute type in the catalog has
a target, non-AWS targets never touch ALB/elbv2, the public address comes from the Ingress status,
and Beta targets refuse readably when not enabled."""
import json
import uuid

import kubernetes.client as k8s_client
import pytest
from shared.cloud_catalog import PROVIDERS, is_kubernetes

from api.k8s import targets as targets_mod
from api.k8s.targets import (
    ACCESS,
    CIDR_SOURCES,
    HOST_MODE_CHECKS,
    PUBLIC_ADDRESS_SOURCES,
    TARGETS,
    ClusterTarget,
    K8sTargetUnavailable,
    target_id_for,
)
from api.tests.test_k8s_deployer_golden import FakeK8sApi

pytestmark = pytest.mark.django_db


def test_every_kubernetes_compute_type_in_the_catalog_has_a_target():
    kubernetes_compute = {c.id for p in PROVIDERS.values() for c in p.compute if is_kubernetes(c.id)}
    assert kubernetes_compute <= set(TARGETS)


@pytest.mark.parametrize("target_id", sorted(TARGETS))
def test_every_target_names_known_strategies(target_id):
    spec = TARGETS[target_id]
    access = spec["access"]
    names = [access] if isinstance(access, str) else [v for k, v in access.items() if k != "by"]
    assert names and all(name in ACCESS for name in names)
    if isinstance(access, dict):
        assert access["by"].startswith("identity:") and "default" in access
    assert spec["admitted_cidrs"] in CIDR_SOURCES
    assert spec["host_mode_check"] in HOST_MODE_CHECKS
    address = spec["public_address"]
    sources = [address] if isinstance(address, str) else [v for k, v in address.items() if k != "by"]
    assert sources and all(source in PUBLIC_ADDRESS_SOURCES for source in sources)
    assert spec["ingress"]["class_name"] and spec["ingress"]["paths"]


def _brokered_target(target_id, is_mock=False):
    infra = type("Infra", (), {"id": uuid.uuid4(), "compute_type": target_id, "is_mock": is_mock, "code": "x"})()
    return ClusterTarget(target_id, None, infra, None)


@pytest.mark.parametrize("target_id", ["gke_autopilot", "aks"])
def test_gke_and_aks_get_short_lived_access_from_infrastructure_service(target_id, monkeypatch):
    from contextlib import contextmanager

    assert {"cluster", "endpoint_and_ca", "token", "where"} <= set(TARGETS[target_id]["real_access"])
    fetched, built = [], {}
    accesses = iter([
        {"endpoint": "https://10.0.0.1", "ca_data": "Q0E=", "token": "t1", "expires_at": 0},
        {"endpoint": "https://10.0.0.1", "ca_data": "Q0E=", "token": "t2", "expires_at": 10**10},
    ])

    def fetch(infra_id):
        fetched.append(infra_id)
        return next(accesses)

    @contextmanager
    def fake_client(infrastructure, mode, **kwargs):
        built.update(kwargs)
        yield object()

    monkeypatch.setattr("api.k8s.cluster_access_client.fetch_cluster_access", fetch)
    monkeypatch.setattr(targets_mod, "k8s_api_client", fake_client)
    target = _brokered_target(target_id)
    with target.connect(target.prepare()):
        pass
    assert (built["endpoint"], built["ca_data"], built["token"]) == ("https://10.0.0.1", "Q0E=", "t1")
    assert built["token_provider"]() == "t2"
    assert built["token_provider"]() == "t2"
    assert fetched == [target.infrastructure.id] * 2


def test_broker_refusals_surface_readably(monkeypatch):
    from api.k8s.cluster_access_client import ClusterAccessError

    def refuse(_infra_id):
        raise ClusterAccessError("Google Cloud onboarding stores no credential yet")

    monkeypatch.setattr("api.k8s.cluster_access_client.fetch_cluster_access", refuse)
    target = _brokered_target("gke_autopilot")
    with pytest.raises(K8sTargetUnavailable, match="stores no credential"), target.connect(target.prepare()):
        pass


@pytest.mark.parametrize("target_id", ["gke_autopilot", "aks"])
def test_demo_infrastructures_never_ask_the_broker(target_id, monkeypatch):
    from api.k8s import deployer as deployer_mod

    def boom(_infra_id):
        raise AssertionError("a demo infrastructure must not fetch cluster access")

    monkeypatch.setattr("api.k8s.cluster_access_client.fetch_cluster_access", boom)
    monkeypatch.setattr(deployer_mod, "is_dev_mode", lambda _mode: True)
    with deployer_mod.connect_target(_brokered_target(target_id, is_mock=True)) as apis:
        assert apis is not None


class _Response:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body


@pytest.mark.parametrize("response,message", [
    (_Response(409, {"error": "This infrastructure has no Kubernetes cluster yet"}), "no Kubernetes cluster yet"),
    (_Response(500, "oops"), r"HTTP 500"),
    (_Response(200, {"endpoint": "http://plain", "ca_data": "x", "token": "t", "expires_at": 1}), "non-HTTPS"),
    (_Response(200, {"endpoint": "https://x"}), "incomplete"),
])
def test_cluster_access_client_validates_the_broker_response(monkeypatch, response, message):
    from shared.resilience import http_client

    from api.k8s import cluster_access_client

    monkeypatch.setattr(http_client.ResilientHttpClient, "get", lambda self, *a, **k: response)
    with pytest.raises(cluster_access_client.ClusterAccessError, match=message):
        cluster_access_client.fetch_cluster_access(uuid.uuid4())


@pytest.mark.parametrize("target_id", ["gke_autopilot", "aks", "kubeconfig"])
def test_non_aws_targets_never_use_alb_annotations_or_aws_lookups(target_id):
    spec = TARGETS[target_id]
    flat = json.dumps(spec["ingress"])
    assert "alb.ingress.kubernetes.io" not in flat
    assert spec["admitted_cidrs"] in ("none", "static") and spec["host_mode_check"] == "none"
    assert spec.get("admitted_namespaces") or spec.get("static_admitted_cidrs"), \
        "the app NetworkPolicy must admit this cluster's ingress traffic"
    assert spec["public_address"] == "ingress_status"


def test_override_is_test_only(monkeypatch):
    infra = type("Infra", (), {"compute_type": "eks"})()
    monkeypatch.setenv("LAUNCHPAD_K8S_TARGET", "kubeconfig")
    monkeypatch.delenv("DEPLOY_ENV", raising=False)
    assert target_id_for(infra) == "kubeconfig"
    monkeypatch.setenv("DEPLOY_ENV", "production")
    with pytest.raises(K8sTargetUnavailable, match="refused in production"):
        target_id_for(infra)
    monkeypatch.delenv("DEPLOY_ENV")
    monkeypatch.setenv("LAUNCHPAD_K8S_TARGET", "nope")
    with pytest.raises(K8sTargetUnavailable, match="not a known"):
        target_id_for(infra)


def _ingress_with(hostname=None, ip=None):
    return k8s_client.V1Ingress(status=k8s_client.V1IngressStatus(load_balancer=k8s_client.V1IngressLoadBalancerStatus(
        ingress=[k8s_client.V1IngressLoadBalancerIngress(hostname=hostname, ip=ip)])))


@pytest.mark.parametrize("entry,expected", [
    ({"hostname": "lb.example.net"}, "lb.example.net"),
    ({"ip": "34.120.1.2"}, "34.120.1.2"),
    ({}, None),
])
def test_public_address_comes_from_the_ingress_status(entry, expected):
    networking = type("Net", (), {"read_namespaced_ingress": lambda self, name, ns: _ingress_with(**entry)})()
    apis = type("Apis", (), {"networking": networking})()
    target = ClusterTarget("kubeconfig", None, object(), None)
    target.spec = {**target.spec, "public_address_wait_seconds": 0}
    assert target.public_address(apis, "app-x", "x") == expected


def test_public_address_waits_for_the_ingress_controller_to_publish_it(monkeypatch):
    answers = iter([_ingress_with(), _ingress_with(), _ingress_with(ip="10.0.0.9")])
    networking = type("Net", (), {"read_namespaced_ingress": lambda self, name, ns: next(answers)})()
    apis = type("Apis", (), {"networking": networking})()
    sleeps = []
    monkeypatch.setattr(targets_mod.time, "sleep", sleeps.append)
    assert ClusterTarget("kubeconfig", None, object(), None).public_address(apis, "app-x", "x") == "10.0.0.9"
    assert len(sleeps) == 2


@pytest.fixture
def kubeconfig_app(schema_db, settings, monkeypatch, tmp_path):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.EKS_HOST_MODE_ENABLED = True
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.write_text("apiVersion: v1\nkind: Config\n")
    monkeypatch.setenv("LAUNCHPAD_K8S_TARGET", "kubeconfig")
    monkeypatch.setenv("LAUNCHPAD_K8S_KUBECONFIG", str(kubeconfig))
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.io", user_name="k")
    infra = Infrastructure.objects.create(
        user=user, name="kind", cloud_provider="aws", compute_type="eks", max_cpu=4.0, max_memory=8.0,
        is_mock=False, code="210987654321", is_cloud_authenticated=True,
    )
    environment = Environment.objects.create(infrastructure=infra, status="ACTIVE")
    app = Application.objects.create(
        user=user, infrastructure=infra, name="kind-app", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="a" * 16, port=8080, alloted_cpu=0.25, alloted_memory=0.5,
    )
    return app, environment


def test_kubeconfig_target_deploys_a_plain_nginx_ingress_and_records_the_address(kubeconfig_app, monkeypatch):
    from api.k8s.deployer import K8sDeployer

    app, environment = kubeconfig_app
    log = []

    class FakeClient:
        def close(self):
            log.append(["closed"])

    monkeypatch.setattr("kubernetes.config.new_client_from_config", lambda **kwargs: FakeClient())

    class Networking(FakeK8sApi):
        def read_namespaced_ingress(self, name, namespace):
            return _ingress_with(hostname="localhost")

    monkeypatch.setattr(k8s_client, "CoreV1Api", lambda _c: FakeK8sApi("CoreV1Api", log))
    monkeypatch.setattr(k8s_client, "AppsV1Api", lambda _c: FakeK8sApi("AppsV1Api", log))
    monkeypatch.setattr(k8s_client, "NetworkingV1Api", lambda _c: Networking("NetworkingV1Api", log))
    monkeypatch.setattr("time.sleep", lambda *_a: None)

    refs = K8sDeployer(None, app, environment).deploy("kind-app:v1", [])

    ingress = next(call for call in log if call[1:3] == ["NetworkingV1Api", "create_namespaced_ingress"])[3][1]
    assert ingress["spec"]["ingressClassName"] == "nginx"
    assert ingress["spec"]["rules"][0]["http"]["paths"][0]["path"] == "/kind-app"
    assert ingress["spec"]["rules"][0]["http"]["paths"][0]["pathType"] == "Prefix"
    assert not ingress["metadata"].get("annotations")
    assert not [c for c in log if c[1:3] == ["NetworkingV1Api", "create_namespaced_ingress"]][1:], \
        "no host ingress for a target without host-mode support"
    assert refs["runtime"] == "kubernetes" and refs["public_address"] == "localhost"
    serving = next(call[3][1] for call in log if call[2] == "create_namespaced_network_policy"
                   and call[3][1]["metadata"]["name"] == "allow-serving-port")
    peers = serving["spec"]["ingress"][0]["from"]
    assert {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "ingress-nginx"}}} in peers
    app.refresh_from_db()
    assert app.runtime_refs["public_address"] == "localhost"
    assert ["closed"] in log


def test_the_cleanup_worker_accepts_every_kubernetes_runtime_ref():
    assert targets_mod.K8S_RUNTIME_REFS == {"eks", "kubernetes"}
