"""Golden test for the real (non-mock) EKS deploy path of api/k8s/deployer.py.

Records everything the deployer does at its outer boundaries: every AWS call made through the
customer session (with arguments), the Kubernetes API client configuration, every Kubernetes
API call in order with its fully serialized body, and the persisted side effects. The
recording must stay byte-identical to the committed golden files while the deploy path is
made cloud-neutral. Regenerate only for an intended AWS behaviour change:
    LAUNCHPAD_UPDATE_GOLDEN=1 python -m pytest api/tests/test_k8s_deployer_golden.py
"""
import base64
import json
import os
import uuid
from pathlib import Path

import kubernetes.client as k8s_client
import pytest

pytestmark = pytest.mark.django_db

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
ACCOUNT_ID = "210987654321"
CLUSTER_ARN = f"arn:aws:eks:us-west-2:{ACCOUNT_ID}:cluster/lp-golden"
ALB_DNS = "k8s-launchpadalb-0123456789-1234567890.us-west-2.elb.amazonaws.com"
ALB_ARN = f"arn:aws:elasticloadbalancing:us-west-2:{ACCOUNT_ID}:loadbalancer/app/k8s-launchpad/abc"
CA_PEM = b"-----BEGIN CERTIFICATE-----\ngolden\n-----END CERTIFICATE-----\n"
REAL_API_CLIENT = k8s_client.ApiClient


def _sanitize(value):
    return REAL_API_CLIENT().sanitize_for_serialization(value)


class FakeAwsClient:
    def __init__(self, service, log, scenario):
        self.service, self.log, self.scenario = service, log, scenario

    def __getattr__(self, operation):
        def call(**kwargs):
            self.log.append(["aws", self.service, operation, _sanitize(kwargs)])
            return self.scenario.respond(self.service, operation, kwargs)
        return call


class FakeSession:
    region_name = "us-west-2"

    def __init__(self, log, scenario):
        self.log, self.scenario = log, scenario

    def client(self, service, config=None):
        return FakeAwsClient(service, self.log, self.scenario)


class Scenario:
    def __init__(self, *, https_listener: bool):
        self.https_listener = https_listener

    def respond(self, service, operation, kwargs):
        if (service, operation) == ("eks", "describe_cluster"):
            return {"cluster": {"endpoint": "https://GOLDEN.gr7.us-west-2.eks.amazonaws.com",
                                "certificateAuthority": {"data": base64.b64encode(CA_PEM).decode()}}}
        if (service, operation) == ("sts", "assume_role"):
            return {"Credentials": {"AccessKeyId": "ASIAGOLDEN", "SecretAccessKey": "golden-secret",
                                    "SessionToken": "golden-token"}}
        if (service, operation) == ("elbv2", "describe_load_balancers"):
            return {"LoadBalancers": [{"DNSName": ALB_DNS, "LoadBalancerArn": ALB_ARN}]}
        if (service, operation) == ("elbv2", "describe_listeners"):
            listeners = [{"Port": 80, "ListenerArn": f"{ALB_ARN}/80"}]
            if self.https_listener:
                listeners.append({"Port": 443, "ListenerArn": f"{ALB_ARN}/443"})
            return {"Listeners": listeners}
        if (service, operation) == ("ec2", "describe_subnets"):
            return {"Subnets": [{"CidrBlock": "10.0.0.0/24"}, {"CidrBlock": "10.0.1.0/24"}]}
        raise AssertionError(f"unexpected AWS call {service}.{operation}")


class FakeK8sApi:
    def __init__(self, name, log):
        self.name, self.log = name, log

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
            return None
        return call


@pytest.fixture
def recorder(monkeypatch):
    log = []

    class FakeApiClient:
        def __init__(self, configuration):
            log.append(["k8s-config", configuration.host, configuration.api_key_prefix,
                        configuration.api_key["authorization"].startswith("k8s-aws-v1."),
                        configuration.refresh_api_key_hook is not None,
                        Path(configuration.ssl_ca_cert).read_bytes().decode()])

        def close(self):
            log.append(["k8s-close"])

    monkeypatch.setattr(k8s_client, "ApiClient", FakeApiClient)
    for api in ("CoreV1Api", "AppsV1Api", "NetworkingV1Api"):
        monkeypatch.setattr(k8s_client, api, lambda _client, name=api: FakeK8sApi(name, log))
    monkeypatch.setattr("time.sleep", lambda *_a, **_k: None)
    return log


@pytest.fixture
def application(schema_db, settings):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.EKS_HOST_MODE_ENABLED = True
    settings.PLATFORM_BASE_DOMAIN = "launchpad.aklamaash.me"
    user = User.objects.create(id=uuid.UUID(int=1), email="golden@example.com", user_name="golden")
    infra = Infrastructure.objects.create(
        id=uuid.UUID(int=2), user=user, name="golden-infra", cloud_provider="aws", compute_type="eks",
        max_cpu=4.0, max_memory=8.0, is_mock=False, code=ACCOUNT_ID, is_cloud_authenticated=True,
        metadata={"aws_region": "us-west-2"}, dns_label="0123456789abcdef", tls_status="ISSUED",
        dns_synced=True, https_ready=True,
    )
    Environment.objects.create(
        infrastructure=infra, status="ACTIVE", vpc_id="vpc-golden", cluster_arn=CLUSTER_ARN,
        alb_dns=ALB_DNS, ecr_repository_url=f"{ACCOUNT_ID}.dkr.ecr.us-west-2.amazonaws.com/repo",
    )
    return Application.objects.create(
        id=uuid.UUID(int=3), user=user, infrastructure=infra, name="golden-app",
        project_remote_url="https://github.com/o/r", project_branch="main",
        project_commit_hash="abcdef0123456789", port=8080, alloted_cpu=0.5, alloted_memory=1.0,
        envs={"FOO": "bar"},
    )


def _check_golden(name: str, recording: dict):
    path = GOLDEN_DIR / f"{name}.json"
    text = json.dumps(recording, indent=2, sort_keys=True) + "\n"
    if os.environ.get("LAUNCHPAD_UPDATE_GOLDEN") == "1":
        GOLDEN_DIR.mkdir(exist_ok=True)
        path.write_text(text)
    assert path.exists(), f"missing golden file {path}; generate it with LAUNCHPAD_UPDATE_GOLDEN=1"
    assert text == path.read_text(), f"EKS deploy path drifted from {path.name}"


def _deploy(application, recorder, *, host_mode_settings=True, https_listener=True, settings=None):
    from api.k8s.deployer import EKSDeployer

    if not host_mode_settings:
        settings.EKS_HOST_MODE_ENABLED = False
    session = FakeSession(recorder, Scenario(https_listener=https_listener))
    environment = application.infrastructure.environments.first()
    created = []
    refs = EKSDeployer(session, application, environment).deploy(
        f"{ACCOUNT_ID}.dkr.ecr.us-west-2.amazonaws.com/repo:golden-app-abcdef0", created,
    )
    application.refresh_from_db()
    return {
        "calls": recorder,
        "refs": refs,
        "created_resources": [list(r) for r in created],
        "runtime_refs": application.runtime_refs,
        "host_route_applied": application.host_route_applied,
    }


def test_eks_host_mode_deploy_is_unchanged(application, recorder, settings):
    _check_golden("eks_deploy_host_mode", _deploy(application, recorder, settings=settings))


def test_eks_path_mode_deploy_is_unchanged(application, recorder, settings):
    _check_golden("eks_deploy_path_mode",
                  _deploy(application, recorder, host_mode_settings=False, settings=settings))


def test_eks_deploy_falls_back_to_path_mode_when_the_https_listener_is_missing(application, recorder, settings):
    _check_golden("eks_deploy_live_check_fallback",
                  _deploy(application, recorder, https_listener=False, settings=settings))


def test_eks_runtime_resource_delete_is_unchanged(application, recorder):
    from api.k8s.deployer import delete_runtime_resources, runtime_refs_for

    session = FakeSession(recorder, Scenario(https_listener=True))
    environment = application.infrastructure.environments.first()
    delete_runtime_resources(session, application.infrastructure, environment, runtime_refs_for("golden-app"))
    _check_golden("eks_delete", {"calls": recorder})
