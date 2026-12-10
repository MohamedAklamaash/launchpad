"""Golden deploys for the GKE Autopilot and AKS cluster targets (mock-verified).

The cloud-neutral K8sDeployer (#246) runs against a recording fake API server, with cluster
access brokered by infrastructure-service (#266) and stubbed here. Pins, per target, the exact
Kubernetes calls: ingress class and annotations from cluster_targets.json, the NetworkPolicy
admitting that cloud's ingress source, the bearer/CA handed to the client, and the public
address read from Ingress.status. Regenerate deliberately:
    LAUNCHPAD_UPDATE_GOLDEN=1 python -m pytest api/tests/test_k8s_target_golden.py
"""
import base64
import json
import os
import uuid
from pathlib import Path

import kubernetes.client as k8s_client
import pytest

from api.tests.test_k8s_deployer_golden import GOLDEN_DIR, _sanitize

pytestmark = pytest.mark.django_db

CA_PEM = b"-----BEGIN CERTIFICATE-----\ngolden-target\n-----END CERTIFICATE-----\n"
TARGETS = {
    "gke_autopilot": {
        "provider": "gcp", "code": "acme-prod-123", "address": "34.120.7.9",
        "cluster": "projects/acme-prod-123/locations/us-central1/clusters/lp-golden",
        "registry": "us-central1-docker.pkg.dev/acme-prod-123/lp-golden",
        "endpoint": "https://34.118.0.10",
    },
    "aks": {
        "provider": "azure", "code": "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f", "address": "20.31.4.5",
        "cluster": ("/subscriptions/6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f/resourceGroups/launchpad-acme"
                    "/providers/Microsoft.ContainerService/managedClusters/lp-golden"),
        "registry": "lpgolden.azurecr.io",
        "endpoint": "https://lp-golden.hcp.westeurope.azmk8s.io:443",
    },
}


TARGETS_CLASS = {"gke_autopilot": "gce", "aks": "webapprouting.kubernetes.azure.com"}


class FakeK8sApi:
    def __init__(self, name, log, address):
        self.name, self.log, self.address = name, log, address

    def __getattr__(self, method):
        def call(*args, **kwargs):
            self.log.append(["k8s", self.name, method, _sanitize(list(args)), _sanitize(kwargs)])
            if method == "read_namespaced_deployment":
                return k8s_client.V1Deployment(
                    metadata=k8s_client.V1ObjectMeta(generation=1),
                    spec=k8s_client.V1DeploymentSpec(replicas=1, selector=k8s_client.V1LabelSelector(),
                                                     template=k8s_client.V1PodTemplateSpec()),
                    status=k8s_client.V1DeploymentStatus(observed_generation=1, updated_replicas=1,
                                                         replicas=1, available_replicas=1),
                )
            if method == "read_namespaced_ingress":
                return k8s_client.V1Ingress(status=k8s_client.V1IngressStatus(
                    load_balancer=k8s_client.V1IngressLoadBalancerStatus(
                        ingress=[k8s_client.V1IngressLoadBalancerIngress(ip=self.address)])))
            return None
        return call


def _recorder(monkeypatch, target_id):
    log = []
    spec = TARGETS[target_id]

    class FakeApiClient:
        def __init__(self, configuration):
            log.append(["k8s-config", configuration.host, configuration.api_key_prefix,
                        configuration.api_key["authorization"], configuration.refresh_api_key_hook is not None,
                        Path(configuration.ssl_ca_cert).read_bytes().decode()])

        def close(self):
            log.append(["k8s-close"])

    def broker(infra_id):
        log.append(["broker", str(infra_id)])
        return {"endpoint": spec["endpoint"], "ca_data": base64.b64encode(CA_PEM).decode(),
                "token": f"golden-{target_id}-bearer", "expires_at": 4102444800}

    monkeypatch.setattr(k8s_client, "ApiClient", FakeApiClient)
    for api in ("CoreV1Api", "AppsV1Api", "NetworkingV1Api"):
        monkeypatch.setattr(k8s_client, api, lambda _client, name=api: FakeK8sApi(name, log, spec["address"]))
    monkeypatch.setattr("api.k8s.cluster_access_client.fetch_cluster_access", broker)
    monkeypatch.setattr("time.sleep", lambda *_a, **_k: None)
    return log


def _application(target_id):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    spec = TARGETS[target_id]
    user = User.objects.create(id=uuid.UUID(int=11), email="golden-target@example.com", user_name="golden")
    infra = Infrastructure.objects.create(
        id=uuid.UUID(int=12), user=user, name="golden-infra", cloud_provider=spec["provider"],
        compute_type=target_id, max_cpu=4.0, max_memory=8.0, is_mock=False, code=spec["code"],
        is_cloud_authenticated=True,
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE", cluster_arn=spec["cluster"],
                               ecr_repository_url=spec["registry"])
    return Application.objects.create(
        id=uuid.UUID(int=13), user=user, infrastructure=infra, name="golden-app",
        project_remote_url="https://github.com/o/r", project_branch="main",
        project_commit_hash="abcdef0123456789", port=8080, alloted_cpu=0.5, alloted_memory=1.0,
        envs={"FOO": "bar"},
    )


def _check(name, recording):
    path = GOLDEN_DIR / f"{name}.json"
    text = json.dumps(recording, indent=2, sort_keys=True) + "\n"
    if os.environ.get("LAUNCHPAD_UPDATE_GOLDEN") == "1":
        path.write_text(text)
    assert path.exists(), f"missing golden file {path}; generate it with LAUNCHPAD_UPDATE_GOLDEN=1"
    assert text == path.read_text(), f"{name} drifted from {path.name}"


@pytest.mark.parametrize("target_id", sorted(TARGETS))
def test_target_deploy_is_pinned(schema_db, settings, monkeypatch, target_id):
    from api.k8s.deployer import K8sDeployer

    settings.EKS_HOST_MODE_ENABLED = False
    monkeypatch.delenv("LAUNCHPAD_K8S_TARGET", raising=False)
    log = _recorder(monkeypatch, target_id)
    application = _application(target_id)
    environment = application.infrastructure.environments.first()
    created = []
    refs = K8sDeployer(None, application, environment).deploy(f"{TARGETS[target_id]['registry']}:golden", created)
    application.refresh_from_db()
    recording = {
        "calls": log, "refs": refs, "created_resources": [list(r) for r in created],
        "runtime_refs": application.runtime_refs,
    }
    flat = json.dumps(recording)
    assert "alb.ingress.kubernetes.io" not in flat and "elbv2" not in flat
    assert TARGETS[target_id]["address"] in flat
    assert f'"ingressClassName": "{TARGETS_CLASS[target_id]}"' in flat
    _check(f"{target_id}_deploy", recording)
