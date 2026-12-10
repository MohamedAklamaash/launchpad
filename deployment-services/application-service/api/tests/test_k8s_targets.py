"""Cluster targets: the data drives the deployer, every Kubernetes compute type in the catalog has
a target, non-AWS targets never touch ALB/elbv2, the public address comes from the Ingress status,
and Preview targets refuse readably."""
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
    assert spec["access"] in ACCESS
    assert spec["admitted_cidrs"] in CIDR_SOURCES
    assert spec["host_mode_check"] in HOST_MODE_CHECKS
    assert spec["public_address"] in PUBLIC_ADDRESS_SOURCES
    assert spec["ingress"]["class_name"] and spec["ingress"]["paths"]


@pytest.mark.parametrize("target_id", ["gke_autopilot", "aks"])
def test_preview_targets_document_their_real_calls_and_refuse_readably(target_id):
    assert {"cluster", "endpoint_and_ca", "token"} <= set(TARGETS[target_id]["real_access"])
    infra = type("Infra", (), {"compute_type": target_id, "is_mock": False, "code": "x"})()
    target = ClusterTarget(target_id, None, infra, None)
    with pytest.raises(K8sTargetUnavailable, match=rf"Preview.*{target_id}\.real_access"), \
            target.connect(target.prepare()):
        pass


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
