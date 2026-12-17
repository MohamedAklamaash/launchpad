"""Kubernetes cluster targets: the only place the deploy path knows which cloud a cluster is in.

A target is data (cluster_targets.json, keyed by compute type) plus one access adapter that
knows how to reach the cluster's API server. The deployer asks its target for the ingress
class, annotations and path patterns, how to connect, which CIDRs the app's NetworkPolicy
admits, whether host mode is live, and where the public address comes from.
"""
import json
import logging
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from aws.alb import ALBClient
from aws.eks import EKSClient, assume_deploy_role, cluster_name_from_arn
from kubernetes import client as k8s
from shared.k8s.client import k8s_api_client, kubeconfig_api_client
from shared.k8s.token import mint_eks_token
from shared.mode import is_production_deploy

from api.common.envs.application import app_config

logger = logging.getLogger("api.k8s.deployer")

TARGETS = {
    key: value
    for key, value in json.loads((Path(__file__).resolve().parent / "cluster_targets.json").read_text()).items()
    if not key.startswith("_")
}
TARGET_OVERRIDE_ENV = "LAUNCHPAD_K8S_TARGET"
KUBECONFIG_ENV = "LAUNCHPAD_K8S_KUBECONFIG"
KUBECONFIG_CONTEXT_ENV = "LAUNCHPAD_K8S_CONTEXT"
K8S_RUNTIME_REFS = frozenset(spec["runtime_ref"] for spec in TARGETS.values())


class K8sTargetUnavailable(Exception):
    code = "k8s_target_unavailable"


@dataclass(frozen=True, slots=True)
class K8sApis:
    core: object
    apps: object
    networking: object
    # Aggregated APIs the cluster may or may not serve (metrics.k8s.io); callers handle 404.
    custom: object = None
    # batch/v1 Jobs: in-cluster image builds on a cluster the customer brings.
    batch: object = None


def _apis_from(api_client) -> K8sApis:
    return K8sApis(
        core=k8s.CoreV1Api(api_client),
        apps=k8s.AppsV1Api(api_client),
        networking=k8s.NetworkingV1Api(api_client),
        custom=k8s.CustomObjectsApi(api_client),
        batch=k8s.BatchV1Api(api_client),
    )


def target_id_for(infrastructure) -> str:
    override = os.environ.get(TARGET_OVERRIDE_ENV, "").strip()
    if override:
        if is_production_deploy():
            raise K8sTargetUnavailable(f"{TARGET_OVERRIDE_ENV} is a test-only override and is refused in production.")
        if override not in TARGETS:
            raise K8sTargetUnavailable(f"{TARGET_OVERRIDE_ENV}={override!r} is not a known Kubernetes target.")
        return override
    compute_type = getattr(infrastructure, "compute_type", None)
    if compute_type not in TARGETS:
        raise K8sTargetUnavailable(f"No Kubernetes target for compute type {compute_type!r}.")
    return compute_type


def _find_group_alb_arn(elbv2_client, dns_name: str) -> str | None:
    target = dns_name.rstrip(".").lower()
    marker = None
    while True:
        response = elbv2_client.describe_load_balancers(**({"Marker": marker} if marker else {}))
        for lb in response.get("LoadBalancers", []):
            if lb.get("DNSName", "").rstrip(".").lower() == target:
                return lb.get("LoadBalancerArn")
        marker = response.get("NextMarker")
        if not marker:
            return None


class EksAccess:
    needs_platform_session = True

    def __init__(self, target):
        self.target = target

    def cluster_name(self, environment) -> str:
        return cluster_name_from_arn(environment.cluster_arn)

    def prepare(self, config):
        return EKSClient(self.target.session, config=config).describe_cluster(self.target.cluster_name)

    @contextmanager
    def connect(self, prepared, config):
        session, cluster_name = self.target.session, self.target.cluster_name
        region = session.region_name
        deploy_session = assume_deploy_role(session, self.target.infrastructure.code, cluster_name, region, config=config)

        def mint():
            return mint_eks_token(deploy_session, cluster_name, region)

        with k8s_api_client(
            self.target.infrastructure,
            app_config.mode,
            endpoint=prepared["endpoint"],
            ca_data=prepared["ca_data"],
            token=mint(),
            token_provider=mint,
        ) as api:
            yield api


class KubeconfigAccess:
    needs_platform_session = False

    def __init__(self, target):
        self.target = target

    def cluster_name(self, environment) -> str | None:
        return None

    def prepare(self, config):
        return None

    @contextmanager
    def connect(self, prepared, config):
        path = os.environ.get(KUBECONFIG_ENV, "").strip()
        if not path:
            raise K8sTargetUnavailable(f"The kubeconfig target needs {KUBECONFIG_ENV} (path to a kubeconfig file).")
        context = os.environ.get(KUBECONFIG_CONTEXT_ENV, "").strip() or None
        with kubeconfig_api_client(self.target.infrastructure, app_config.mode, config_file=path, context=context) as api:
            yield api


TOKEN_REFRESH_MARGIN_SECONDS = 300


class BrokeredAccess:
    """GKE/AKS: infrastructure-service mints short-lived API access from the provider credential
    it holds (its adapter's cluster_access port); this side never sees that credential."""

    needs_platform_session = False

    def __init__(self, target):
        self.target = target

    def cluster_name(self, environment) -> str | None:
        arn = getattr(environment, "cluster_arn", None) if environment is not None else None
        return arn.rsplit("/", 1)[-1] if arn else None

    def prepare(self, config):
        return None

    def _fetch(self) -> dict:
        from api.k8s.cluster_access_client import (
            ClusterAccessError,
            fetch_cluster_access,
        )

        try:
            return fetch_cluster_access(self.target.infrastructure.id)
        except ClusterAccessError as e:
            raise K8sTargetUnavailable(str(e)) from None

    @contextmanager
    def connect(self, prepared, config):
        access = self._fetch()

        def token():
            if int(access["expires_at"]) - time.time() < TOKEN_REFRESH_MARGIN_SECONDS:
                access.update(self._fetch())
            return access["token"]

        with k8s_api_client(
            self.target.infrastructure, app_config.mode,
            endpoint=access["endpoint"], ca_data=access["ca_data"], token=access["token"], token_provider=token,
            tls_server_name=access.get("tls_server_name"),
        ) as api:
            yield api


class AgentAccess(BrokeredAccess):
    """A cluster Launchpad cannot dial: every call goes through infrastructure-service's agent relay
    to the in-cluster agent (api/k8s/agent_relay_client.py). No endpoint, CA or token on this side."""

    @contextmanager
    def connect(self, prepared, config):
        from api.k8s.agent_relay_client import agent_api_client

        with agent_api_client(self.target.infrastructure, app_config.mode) as api:
            yield api


ACCESS = {"eks": EksAccess, "kubeconfig": KubeconfigAccess, "brokered": BrokeredAccess, "agent": AgentAccess}
IDENTITY_PREFIX = "identity:"


def resolve_choice(value, infrastructure):
    """A target spec value is a constant, or a choice keyed by an identity value the onboarding
    script reported: {"by": "identity:connect_mode", "default": "brokered", "agent": "agent"}."""
    if not isinstance(value, dict) or "by" not in value:
        return value
    key = value["by"].removeprefix(IDENTITY_PREFIX)
    identity = getattr(infrastructure, "provider_identity", None)
    reported = identity.get(key) if isinstance(identity, dict) else None
    chosen = value.get(str(reported)) if reported not in (None, "") else None
    return chosen if chosen is not None else value["default"]


def access_name_for(spec: dict, infrastructure) -> str:
    return resolve_choice(spec["access"], infrastructure)


def platform_session(infrastructure, config=None):
    """Launchpad's AWS session for this infrastructure, or None when its runtime is reached
    without one (brokered or kubeconfig Kubernetes targets)."""
    if not needs_platform_session(infrastructure):
        return None
    from aws.session import create_boto3_session

    return create_boto3_session(infrastructure, config=config)


def runs_on_kubernetes_objects(application) -> bool:
    """Apps the K8sDeployer deployed (it records runtime_refs), and any real app on Kubernetes
    compute. Simulated demo apps on Kubernetes compute have no objects and keep the demo log path."""
    from shared.cloud_catalog import is_kubernetes

    infrastructure = application.infrastructure
    if getattr(application, "runtime_refs", None):
        return True
    return is_kubernetes(infrastructure.compute_type) and not getattr(infrastructure, "is_mock", False)


def app_namespace(application, slug: str) -> str:
    """Where a deployed app lives: recorded at deploy time in runtime_refs, else what its target
    says (one shared namespace for a cluster the customer brings, app-<slug> otherwise)."""
    refs = getattr(application, "runtime_refs", None)
    recorded = refs.get("namespace") if isinstance(refs, dict) else None
    if recorded:
        return recorded
    try:
        return ClusterTarget.for_infrastructure(None, application.infrastructure, None).namespace_for(slug)
    except K8sTargetUnavailable:
        return f"app-{slug}"


def needs_platform_session(infrastructure) -> bool:
    """Whether reaching this infrastructure's runtime needs Launchpad's own AWS session: always
    for non-Kubernetes compute (ECS), and for Kubernetes targets whose access says so (EKS)."""
    from shared.cloud_catalog import is_kubernetes

    if not is_kubernetes(getattr(infrastructure, "compute_type", None)):
        return True
    try:
        target_id = target_id_for(infrastructure)
    except K8sTargetUnavailable:
        return True
    return ACCESS[access_name_for(TARGETS[target_id], infrastructure)].needs_platform_session


def _aws_public_subnet_cidrs(target) -> list:
    environment = target.environment
    try:
        ec2 = target.session.client("ec2")
        response = ec2.describe_subnets(Filters=[
            {"Name": "vpc-id", "Values": [environment.vpc_id]},
            {"Name": "tag:Type", "Values": ["public"]},
        ])
    except Exception:
        logger.exception(
            "Could not resolve public subnets for vpc %s; the ingress policy for %s will "
            "not admit the load balancer", environment.vpc_id, target.slug_for_logs,
        )
        return []
    return [s["CidrBlock"] for s in response.get("Subnets", []) if s.get("CidrBlock")]


def _aws_alb_https_listener(target) -> tuple:
    environment = target.environment
    if not environment.alb_dns:
        return False, "eks_alb_not_discovered"
    try:
        elbv2 = target.session.client("elbv2")
        lb_arn = _find_group_alb_arn(elbv2, environment.alb_dns)
        if lb_arn is None:
            return False, "eks_alb_live_check_failed"

        alb = ALBClient(target.session)
        https_listener_arn = alb.get_listener_arn(lb_arn, port=443)
        if not https_listener_arn:
            return False, "eks_https_listener_not_applied"
    except Exception:
        logger.warning(
            "EKS host-mode live check failed for %s (deploying in path mode)",
            target.slug_for_logs, exc_info=True,
        )
        return False, "eks_alb_live_check_failed"
    return True, None


ADDRESS_POLL_INTERVAL_SECONDS = 2


def _wait_for_load_balancer(target, read, what: str):
    deadline = time.monotonic() + target.spec.get("public_address_wait_seconds", 0)
    while True:
        status = read()
        entries = (status and status.load_balancer and status.load_balancer.ingress) or []
        for entry in entries:
            if entry.hostname or entry.ip:
                return entry.hostname or entry.ip
        if time.monotonic() >= deadline:
            logger.warning("%s has no public address yet; deploy continues without one", what)
            return None
        time.sleep(ADDRESS_POLL_INTERVAL_SECONDS)


def _address_from_ingress_status(target, apis, namespace: str, name: str) -> str | None:
    return _wait_for_load_balancer(
        target, lambda: apis.networking.read_namespaced_ingress(name, namespace).status, f"Ingress {namespace}/{name}",
    )


def _address_from_service_status(target, apis, namespace: str, name: str) -> str | None:
    """A Service of type LoadBalancer (MetalLB, a cloud LB): the address it was given."""
    return _wait_for_load_balancer(
        target, lambda: apis.core.read_namespaced_service(name, namespace).status, f"Service {namespace}/{name}",
    )


def _address_from_node_port(target, apis, namespace: str, name: str) -> str | None:
    """A Service of type NodePort: the node address the onboarding script reported plus the port
    the cluster allotted. Reading nodes needs cluster-wide access the Role does not have."""
    node = target._resolve(target.spec.get("node_address", "identity:node_address"))
    if not node:
        logger.warning("NodePort Service %s/%s: the onboarding script reported no node address", namespace, name)
        return None
    service = apis.core.read_namespaced_service(name, namespace)
    port = next((p.node_port for p in (service.spec.ports or []) if p.node_port), None)
    return f"{node}:{port}" if port else None


CIDR_SOURCES = {
    "aws_public_subnets": _aws_public_subnet_cidrs,
    "static": lambda target: list(target.spec.get("static_admitted_cidrs", [])),
    "none": lambda target: [],
}
HOST_MODE_CHECKS = {
    "aws_alb_https_listener": _aws_alb_https_listener,
    "none": lambda target: (False, "host_mode_unsupported_for_target"),
}
PUBLIC_ADDRESS_SOURCES = {
    "environment_alb_dns": None,
    "ingress_status": _address_from_ingress_status,
    "service_status": _address_from_service_status,
    "node_port": _address_from_node_port,
}


class ClusterTarget:
    def __init__(self, target_id: str, session, infrastructure, environment, *, cluster_name: str | None = None,
                 slug_for_logs: str | None = None):
        self.id = target_id
        self.spec = TARGETS[target_id]
        self.session = session
        self.infrastructure = infrastructure
        self.environment = environment
        self.slug_for_logs = slug_for_logs
        self.access = ACCESS[access_name_for(self.spec, infrastructure)](self)
        self.cluster_name = cluster_name if cluster_name is not None else self.access.cluster_name(environment)

    @classmethod
    def for_infrastructure(cls, session, infrastructure, environment, **kwargs) -> "ClusterTarget":
        return cls(target_id_for(infrastructure), session, infrastructure, environment, **kwargs)

    @property
    def runtime_ref(self) -> str:
        return self.spec["runtime_ref"]

    def _resolve(self, value):
        """Spec strings "identity:<key>" are read from the infrastructure's provider_identity
        (what the onboarding script reported, validated by infrastructure-service)."""
        if not isinstance(value, str) or not value.startswith(IDENTITY_PREFIX):
            return value
        identity = getattr(self.infrastructure, "provider_identity", None)
        resolved = identity.get(value[len(IDENTITY_PREFIX):]) if isinstance(identity, dict) else None
        return resolved if isinstance(resolved, str) and resolved else None

    @property
    def ingress_class_name(self) -> str:
        name = self._resolve(self.spec["ingress"]["class_name"])
        if not name:
            raise K8sTargetUnavailable("This cluster has no ingress class: re-run the onboarding script.")
        return name

    @property
    def owns_namespace(self) -> bool:
        return "namespace" not in self.spec

    @property
    def service_type(self) -> str:
        """ClusterIP behind an Ingress (default); NodePort or LoadBalancer when the customer chose to
        expose apps without an ingress controller."""
        return resolve_choice(self.spec.get("service_type", "ClusterIP"), self.infrastructure)

    @property
    def uses_ingress(self) -> bool:
        return self.service_type == "ClusterIP"

    @property
    def app_probes(self) -> bool:
        """TCP readiness and liveness probes on the app container (targets that opt in; the EKS
        manifests stay byte-identical to their goldens)."""
        return bool(self.spec.get("app_probes", False))

    def app_hostname(self, slug: str) -> str | None:
        """<slug>.<base domain> when the customer gave the script a base domain that points at the
        ingress controller; apps then answer at the root of their own host as well as under /<slug>."""
        base = self._resolve(self.spec.get("base_domain")) if self.spec.get("base_domain") else None
        return f"{slug}.{base}" if base else None

    def public_url(self, slug: str, address: str | None) -> str | None:
        host = self.app_hostname(slug)
        if host:
            return f"http://{host}/"
        return f"http://{address}/{slug}" if address else None

    def namespace_for(self, slug: str) -> str:
        if self.owns_namespace:
            return f"app-{slug}"
        namespace = self._resolve(self.spec["namespace"])
        if not namespace:
            raise K8sTargetUnavailable("This cluster has no namespace for Launchpad apps: re-run the onboarding script.")
        return namespace

    @property
    def image_pull_secrets(self) -> list:
        return list(self.spec.get("image_pull_secrets", []))

    def ingress_paths(self, slug: str) -> list[tuple[str, str]]:
        return [(p["path"].replace("{slug}", slug), p["path_type"]) for p in self.spec["ingress"]["paths"]]

    def _annotations(self, key: str, health_path: str) -> dict:
        return {k: v.replace("{health_path}", health_path) for k, v in self.spec["ingress"][key].items()}

    def path_annotations(self, health_path: str) -> dict:
        return self._annotations("path_annotations", health_path)

    def host_annotations(self, health_path: str) -> dict:
        return self._annotations("host_annotations", health_path)

    def admitted_cidrs(self) -> list:
        return CIDR_SOURCES[self.spec["admitted_cidrs"]](self)

    def admitted_namespaces(self) -> list:
        return [ns for ns in (self._resolve(v) for v in self.spec.get("admitted_namespaces", [])) if ns]

    def verify_host_listener(self) -> tuple:
        return HOST_MODE_CHECKS[self.spec["host_mode_check"]](self)

    def public_address(self, apis, namespace: str, ingress_name: str) -> str | None:
        source = PUBLIC_ADDRESS_SOURCES[resolve_choice(self.spec["public_address"], self.infrastructure)]
        return source(self, apis, namespace, ingress_name) if source else None

    def prepare(self, config=None):
        return self.access.prepare(config)

    @contextmanager
    def connect(self, prepared, config=None):
        with self.access.connect(prepared, config) as api_client:
            yield _apis_from(api_client)
