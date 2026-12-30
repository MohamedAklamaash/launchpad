import hashlib
import logging
import time
from contextlib import contextmanager

from aws.container_config import (
    HOST_MODE_HEALTH_CHECK_PATH,
    generate_nginx_config,
    inject_routing_envs,
)
from aws.eks import cluster_name_from_arn
from kubernetes import client as k8s
from kubernetes.client.rest import ApiException
from shared.mode import is_dev_mode

from api.build_commands import runtime_command
from api.common.envs.application import app_config
from api.common.host_url import (
    HostUrlNotAvailable,
    build_app_hostname,
    infra_host_ready,
)
from api.common.naming import require_k8s_safe_slug
from api.k8s.targets import (
    K8S_RUNTIME_REFS,
    ClusterTarget,
    K8sApis,
    K8sTargetUnavailable,
    _find_group_alb_arn,
)
from api.mock import mock_k8s

logger = logging.getLogger(__name__)

NGINX_IMAGE = (
    "public.ecr.aws/nginx/nginx@sha256:"
    "8f755514b13901f9dc92627c363552ecfedc2e7e13fa36471e5bf0d4188cf21c"
)
NGINX_PORT = 18080
PRIVILEGED_PORT_LIMIT = 1024
NGINX_UID = 101
NGINX_CACHE_DIR = "/var/cache/nginx"
NGINX_CONFIG_HASH_ANNOTATION = "launchpad.dev/nginx-config-sha256"
SIDECAR_CPU_MILLI = 100
SIDECAR_MEMORY_MI = 128
SIDECAR_RESOURCES = {"cpu": f"{SIDECAR_CPU_MILLI}m", "memory": f"{SIDECAR_MEMORY_MI}Mi"}
ROLLOUT_TIMEOUT_SECONDS = 600
ROLLOUT_POLL_INTERVAL_SECONDS = 10
MAX_FAILURE_MESSAGE_CHARS = 4000
ORDERED_DELETE_KINDS = ("ingress", "service", "cronjob", "deployment", "configmap", "networkpolicy", "namespace")


def namespace_for(slug: str) -> str:
    return f"app-{slug}"


def serving_policy_name(slug: str, owns_namespace: bool) -> str:
    return "allow-serving-port" if owns_namespace else f"{slug}-allow-serving"


def runtime_refs_for(slug: str, runtime: str = "eks", *, namespace: str | None = None,
                     owns_namespace: bool = True) -> dict:
    refs = {
        "runtime": runtime,
        "namespace": namespace or namespace_for(slug),
        "configmap": f"{slug}-nginx",
        "deployment": slug,
        "service": slug,
        "ingress": slug,
        "host_ingress": f"{slug}-host",
    }
    if not owns_namespace:
        refs["namespace_owned"] = False
        refs["networkpolicy"] = serving_policy_name(slug, owns_namespace)
    return refs


@contextmanager
def connect_target(target: ClusterTarget, config=None):
    infrastructure = target.infrastructure
    dev_mode = is_dev_mode(app_config.mode)
    is_mock = bool(getattr(infrastructure, "is_mock", False))
    if is_mock and not dev_mode:
        raise ValueError("Refusing real Kubernetes access against a mock infrastructure")
    if dev_mode and not is_mock:
        raise ValueError("Refusing mock Kubernetes access against a real infrastructure")

    prepared = target.prepare(config)
    if is_mock:
        yield mock_k8s.get_mock_apis(str(infrastructure.id))
        return

    with target.connect(prepared, config) as apis:
        yield apis


@contextmanager
def k8s_apis(session, infrastructure, cluster_name: str, config=None, environment=None):
    target = ClusterTarget.for_infrastructure(session, infrastructure, environment, cluster_name=cluster_name)
    with connect_target(target, config) as apis:
        yield apis


def delete_runtime_resources(session, infrastructure, environment, refs: dict):
    target = ClusterTarget.for_infrastructure(session, infrastructure, environment)
    with connect_target(target) as apis:
        host_ingress_name = refs.get("host_ingress")
        if host_ingress_name:
            delete_object(apis, {"kind": "ingress", "namespace": refs.get("namespace"), "name": host_ingress_name})
        for kind in ORDERED_DELETE_KINDS:
            name = refs.get(kind)
            if kind == "namespace" and refs.get("namespace_owned") is False:
                continue
            if name:
                delete_object(apis, {"kind": kind, "namespace": refs.get("namespace"), "name": name})


def delete_object(apis, ref: dict):
    kind, name = ref["kind"], ref["name"]
    namespace = ref.get("namespace")
    deleters = {
        "ingress": lambda: apis.networking.delete_namespaced_ingress(name, namespace),
        "service": lambda: apis.core.delete_namespaced_service(name, namespace),
        "deployment": lambda: apis.apps.delete_namespaced_deployment(name, namespace),
        "cronjob": lambda: apis.batch.delete_namespaced_cron_job(
            name, namespace, body=k8s.V1DeleteOptions(propagation_policy="Background"),
        ),
        "configmap": lambda: apis.core.delete_namespaced_config_map(name, namespace),
        "networkpolicy": lambda: apis.networking.delete_namespaced_network_policy(name, namespace),
        "namespace": lambda: apis.core.delete_namespace(name),
    }
    if kind not in deleters:
        raise ValueError(f"Unknown Kubernetes resource kind: {kind}")
    try:
        deleters[kind]()
        logger.info(f"Deleted {kind} {name} in {namespace}")
    except ApiException as e:
        if e.status != 404:
            raise
        logger.info(f"{kind} {name} already absent in {namespace}")


def _rollout_complete(deployment) -> bool:
    status = deployment.status
    if status is None:
        return False
    spec_replicas = deployment.spec.replicas if deployment.spec else None
    desired = 1 if spec_replicas is None else spec_replicas
    return (
        (status.observed_generation or 0) >= (deployment.metadata.generation or 0)
        and (status.updated_replicas or 0) >= desired
        and (status.replicas or 0) <= (status.updated_replicas or 0)
        and (status.available_replicas or 0) >= desired
    )


class RolloutFailed(Exception):
    pass


class K8sDeployer:
    def __init__(self, session, application, environment):
        self.session = session
        self.application = application
        self.infrastructure = application.infrastructure
        self.environment = environment
        self.slug = require_k8s_safe_slug(application.name)
        self.target = ClusterTarget.for_infrastructure(
            session, self.infrastructure, environment, slug_for_logs=self.slug,
        )
        self.namespace = self.target.namespace_for(self.slug)
        self.cluster_name = self.target.cluster_name
        self.host_mode, self.app_hostname, self.host_reason = self._resolve_host_routing()

    def _resolve_host_routing(self) -> tuple:
        from django.conf import settings

        # A target with its own base domain (a cluster the customer brings) serves each app on
        # <slug>.<base domain> with no platform DNS or certificate involved.
        own_host = self.target.app_hostname(self.slug)
        if own_host:
            return True, own_host, None
        if not getattr(settings, "EKS_HOST_MODE_ENABLED", False):
            return False, None, "eks_host_mode_disabled"

        ready, reason = infra_host_ready(self.infrastructure)
        if not ready:
            return False, None, reason
        try:
            hostname = build_app_hostname(self.infrastructure.dns_label, self.slug)
        except HostUrlNotAvailable as exc:
            return False, None, exc.reason

        return True, hostname, None

    def _verify_eks_https_listener(self) -> tuple:
        return self.target.verify_host_listener()

    def _alb_subnet_cidrs(self) -> list:
        return self.target.admitted_cidrs()

    def deploy(self, image_uri: str, created_resources: list) -> dict:
        if self.host_mode and not self.target.app_hostname(self.slug):
            live_ready, live_reason = self._verify_eks_https_listener()
            if not live_ready:
                logger.warning(
                    "EKS host-mode live check failed for %s: %s (deploying in path mode)",
                    self.slug, live_reason,
                )
                self.host_mode, self.app_hostname, self.host_reason = False, None, live_reason

        refs = runtime_refs_for(self.slug, self.target.runtime_ref, namespace=self.namespace,
                                owns_namespace=self.target.owns_namespace)
        self.application.runtime_refs = refs
        self.application.save(update_fields=["runtime_refs"])
        with self._apis() as apis:
            self._record(created_resources, "namespace", self._ensure_namespace(apis))
            self._record(created_resources, "configmap", self._apply_config_map(apis))
            self._record(created_resources, "deployment", self._apply_deployment(apis, image_uri))
            self._record(created_resources, "service", self._apply_service(apis))
            if self.target.uses_ingress:
                self._record(created_resources, "ingress", self._apply_ingress(apis))
                if self.host_mode:
                    self._record(created_resources, "ingress", self._apply_host_ingress(apis))
                elif self.application.host_route_applied:
                    delete_object(apis, {"kind": "ingress", "namespace": self.namespace, "name": f"{self.slug}-host"})
            self._wait_for_rollout(apis)
            public_address = self.target.public_address(apis, self.namespace, self.slug)
            public_url = self.target.public_url(self.slug, public_address)
            if public_address or public_url:
                if public_address:
                    refs["public_address"] = public_address
                if public_url:
                    refs["public_url"] = public_url
                self.application.runtime_refs = refs
                self.application.save(update_fields=["runtime_refs"])
        if self.application.host_route_applied != self.host_mode:
            self.application.host_route_applied = self.host_mode
            self.application.save(update_fields=["host_route_applied"])
        return refs

    def delete_object(self, ref: dict):
        with self._apis() as apis:
            delete_object(apis, ref)

    def _record(self, created_resources: list, kind: str, name: str):
        if name:
            created_resources.append(("k8s_object", {"kind": kind, "namespace": self.namespace, "name": name}))

    def _create(self, create, kind: str, name: str) -> str:
        try:
            create()
            logger.info(f"Created {kind} {name} in {self.namespace}")
            return name
        except ApiException as e:
            if e.status != 409:
                raise
            logger.info(f"{kind} {name} already exists in {self.namespace}")
            return None

    def _ensure_namespace(self, apis) -> str | None:
        if not self.target.owns_namespace:
            self._create_network_policies(apis)
            return None
        namespace = k8s.V1Namespace(
            metadata=k8s.V1ObjectMeta(
                name=self.namespace,
                labels={
                    "pod-security.kubernetes.io/enforce": "baseline",
                    "app.kubernetes.io/managed-by": "launchpad",
                },
            )
        )
        created = self._create(lambda: apis.core.create_namespace(namespace), "Namespace", self.namespace)
        self._create_quota(apis)
        self._create_limit_range(apis)
        self._create_network_policies(apis)
        return created

    def _create_quota(self, apis):
        cpu, memory = self._pod_totals()
        quota = k8s.V1ResourceQuota(
            metadata=k8s.V1ObjectMeta(name="launchpad-quota"),
            spec=k8s.V1ResourceQuotaSpec(
                hard={
                    "requests.cpu": f"{2 * cpu}m",
                    "requests.memory": f"{2 * memory}Mi",
                    "limits.cpu": f"{2 * cpu}m",
                    "limits.memory": f"{2 * memory}Mi",
                    "pods": "4",
                }
            ),
        )
        self._create(
            lambda: apis.core.create_namespaced_resource_quota(self.namespace, quota),
            "ResourceQuota", "launchpad-quota",
        )

    def _create_limit_range(self, apis):
        app_resources = self._app_resources()
        limit_range = k8s.V1LimitRange(
            metadata=k8s.V1ObjectMeta(name="launchpad-limits"),
            spec=k8s.V1LimitRangeSpec(
                limits=[
                    k8s.V1LimitRangeItem(
                        type="Container", default=app_resources, default_request=app_resources
                    )
                ]
            ),
        )
        self._create(
            lambda: apis.core.create_namespaced_limit_range(self.namespace, limit_range),
            "LimitRange", "launchpad-limits",
        )

    def _create_network_policies(self, apis):
        policies = [
            k8s.V1NetworkPolicy(
                metadata=k8s.V1ObjectMeta(name="default-deny-ingress"),
                spec=k8s.V1NetworkPolicySpec(pod_selector=k8s.V1LabelSelector(), policy_types=["Ingress"]),
            ),
            k8s.V1NetworkPolicy(
                metadata=k8s.V1ObjectMeta(name=serving_policy_name(self.slug, self.target.owns_namespace)),
                spec=k8s.V1NetworkPolicySpec(
                    pod_selector=k8s.V1LabelSelector(match_labels={"app": self.slug}),
                    policy_types=["Ingress"],
                    ingress=[
                        k8s.V1NetworkPolicyIngressRule(
                            _from=[
                                k8s.V1NetworkPolicyPeer(
                                    namespace_selector=k8s.V1LabelSelector(
                                        match_labels={"kubernetes.io/metadata.name": self.namespace}
                                    )
                                ),
                                *(
                                    k8s.V1NetworkPolicyPeer(ip_block=k8s.V1IPBlock(cidr=cidr))
                                    for cidr in self._alb_subnet_cidrs()
                                ),
                                *(
                                    k8s.V1NetworkPolicyPeer(namespace_selector=k8s.V1LabelSelector(
                                        match_labels={"kubernetes.io/metadata.name": namespace}
                                    ))
                                    for namespace in self.target.admitted_namespaces()
                                ),
                            ],
                            ports=[k8s.V1NetworkPolicyPort(port=NGINX_PORT, protocol="TCP")],
                        )
                    ],
                ),
            ),
            k8s.V1NetworkPolicy(
                metadata=k8s.V1ObjectMeta(name="allow-egress"),
                spec=k8s.V1NetworkPolicySpec(
                    pod_selector=k8s.V1LabelSelector(),
                    policy_types=["Egress"],
                    egress=[k8s.V1NetworkPolicyEgressRule()],
                ),
            ),
        ]
        for policy in policies:
            self._create(
                lambda p=policy: apis.networking.create_namespaced_network_policy(self.namespace, p),
                "NetworkPolicy", policy.metadata.name,
            )

    def _nginx_config(self) -> str:
        return generate_nginx_config(
            self.slug, self.application.port, listen_port=NGINX_PORT,
            host_mode=self.host_mode, app_hostname=self.app_hostname,
        )

    def _apply_config_map(self, apis) -> str:
        name = f"{self.slug}-nginx"
        config_map = k8s.V1ConfigMap(
            metadata=k8s.V1ObjectMeta(name=name),
            data={"nginx.conf": self._nginx_config()},
        )
        created = self._create(
            lambda: apis.core.create_namespaced_config_map(self.namespace, config_map), "ConfigMap", name
        )
        if not created:
            apis.core.patch_namespaced_config_map(name, self.namespace, config_map)
        return created

    def _apply_deployment(self, apis, image_uri: str) -> str:
        deployment = self._deployment_manifest(image_uri)
        created = self._create(
            lambda: apis.apps.create_namespaced_deployment(self.namespace, deployment), "Deployment", self.slug
        )
        if not created:
            apis.apps.patch_namespaced_deployment(self.slug, self.namespace, deployment)
        return created

    def _apply_service(self, apis) -> str:
        service = k8s.V1Service(
            metadata=k8s.V1ObjectMeta(name=self.slug),
            spec=k8s.V1ServiceSpec(
                type=self.target.service_type,
                selector={"app": self.slug},
                ports=[k8s.V1ServicePort(port=80, target_port=NGINX_PORT, protocol="TCP")],
            ),
        )
        created = self._create(
            lambda: apis.core.create_namespaced_service(self.namespace, service), "Service", self.slug
        )
        if not created:
            apis.core.patch_namespaced_service(self.slug, self.namespace, service)
        return created

    def _apply_ingress(self, apis) -> str:
        ingress = self._ingress_manifest()
        created = self._create(
            lambda: apis.networking.create_namespaced_ingress(self.namespace, ingress), "Ingress", self.slug
        )
        if not created:
            apis.networking.patch_namespaced_ingress(self.slug, self.namespace, ingress)
        return created

    def _apply_host_ingress(self, apis) -> str:
        name = f"{self.slug}-host"
        ingress = self._host_ingress_manifest()
        created = self._create(
            lambda: apis.networking.create_namespaced_ingress(self.namespace, ingress), "Ingress", name
        )
        if not created:
            apis.networking.patch_namespaced_ingress(name, self.namespace, ingress)
        return created

    def _app_probes(self) -> dict:
        """The app must accept connections on its port before it gets traffic, and is restarted if it
        stops doing so; TCP, so it works for any protocol the app speaks. Only for targets that opt in."""
        if not self.target.app_probes:
            return {}
        return {
            "readiness_probe": k8s.V1Probe(
                tcp_socket=k8s.V1TCPSocketAction(port=self.application.port),
                initial_delay_seconds=3, period_seconds=5, failure_threshold=12,
            ),
            "liveness_probe": k8s.V1Probe(
                tcp_socket=k8s.V1TCPSocketAction(port=self.application.port),
                initial_delay_seconds=30, period_seconds=15, failure_threshold=4,
            ),
        }

    def _replicas(self) -> int:
        """The app's replica count (desired_count, as on ECS), at least one; sleep scales to zero separately."""
        return max(1, int(getattr(self.application, "desired_count", 1) or 1))

    def _app_resources(self) -> dict:
        cpu = self.application.alloted_cpu or 0.25
        memory = self.application.alloted_memory or 0.5
        return {"cpu": f"{int(cpu * 1000)}m", "memory": f"{int(memory * 1024)}Mi"}

    def _pod_totals(self) -> tuple:
        cpu = int((self.application.alloted_cpu or 0.25) * 1000) + SIDECAR_CPU_MILLI
        memory = int((self.application.alloted_memory or 0.5) * 1024) + SIDECAR_MEMORY_MI
        return cpu, memory

    def _app_env(self) -> list:
        envs = {**(self.application.envs or {}), "PORT": str(self.application.port)}
        env_vars = inject_routing_envs([{"name": k, "value": str(v)} for k, v in envs.items()], self.slug)
        return [k8s.V1EnvVar(name=e["name"], value=e["value"]) for e in env_vars]

    def _security_context(self, run_as_user: int | None = None, bind_low_port: bool = False) -> k8s.V1SecurityContext:
        return k8s.V1SecurityContext(
            allow_privilege_escalation=False,
            capabilities=k8s.V1Capabilities(
                drop=["ALL"], add=["NET_BIND_SERVICE"] if bind_low_port else None,
            ),
            run_as_user=run_as_user,
            run_as_group=run_as_user,
            run_as_non_root=True if run_as_user else None,
        )

    def _deployment_manifest(self, image_uri: str) -> k8s.V1Deployment:
        app_container = k8s.V1Container(
            name=f"{self.slug}-app",
            image=image_uri,
            args=runtime_command(self.application),
            ports=[k8s.V1ContainerPort(container_port=self.application.port)],
            env=self._app_env(),
            resources=k8s.V1ResourceRequirements(
                requests=self._app_resources(), limits=self._app_resources()
            ),
            security_context=self._security_context(bind_low_port=self.application.port < PRIVILEGED_PORT_LIMIT),
            **self._app_probes(),
        )
        nginx_container = k8s.V1Container(
            name=f"{self.slug}-nginx",
            image=NGINX_IMAGE,
            command=["nginx", "-g", "daemon off; pid /tmp/nginx.pid;"],
            ports=[k8s.V1ContainerPort(container_port=NGINX_PORT)],
            volume_mounts=[
                k8s.V1VolumeMount(
                    name="nginx-config", mount_path="/etc/nginx/nginx.conf", sub_path="nginx.conf"
                ),
                k8s.V1VolumeMount(name="nginx-cache", mount_path=NGINX_CACHE_DIR),
            ],
            resources=k8s.V1ResourceRequirements(
                requests=SIDECAR_RESOURCES,
                limits=SIDECAR_RESOURCES,
            ),
            readiness_probe=k8s.V1Probe(
                http_get=k8s.V1HTTPGetAction(
                    path=HOST_MODE_HEALTH_CHECK_PATH if self.host_mode else "/", port=NGINX_PORT,
                ),
                initial_delay_seconds=5,
                period_seconds=10,
            ),
            security_context=self._security_context(run_as_user=NGINX_UID),
        )
        return k8s.V1Deployment(
            metadata=k8s.V1ObjectMeta(name=self.slug, labels={"app": self.slug}),
            spec=k8s.V1DeploymentSpec(
                replicas=self._replicas(),
                selector=k8s.V1LabelSelector(match_labels={"app": self.slug}),
                template=k8s.V1PodTemplateSpec(
                    metadata=k8s.V1ObjectMeta(
                        labels={"app": self.slug},
                        annotations={NGINX_CONFIG_HASH_ANNOTATION: hashlib.sha256(
                            self._nginx_config().encode()
                        ).hexdigest()},
                    ),
                    spec=k8s.V1PodSpec(
                        automount_service_account_token=False,
                        image_pull_secrets=[
                            k8s.V1LocalObjectReference(name=name) for name in self.target.image_pull_secrets
                        ] or None,
                        containers=[app_container, nginx_container],
                        volumes=[
                            k8s.V1Volume(
                                name="nginx-config",
                                config_map=k8s.V1ConfigMapVolumeSource(name=f"{self.slug}-nginx"),
                            ),
                            k8s.V1Volume(name="nginx-cache", empty_dir=k8s.V1EmptyDirVolumeSource()),
                        ],
                    ),
                ),
            ),
        )

    def _ingress_manifest(self) -> k8s.V1Ingress:
        backend = k8s.V1IngressBackend(
            service=k8s.V1IngressServiceBackend(
                name=self.slug, port=k8s.V1ServiceBackendPort(number=80)
            )
        )
        paths = [
            k8s.V1HTTPIngressPath(path=path, path_type=path_type, backend=backend)
            for path, path_type in self.target.ingress_paths(self.slug)
        ]
        return k8s.V1Ingress(
            metadata=k8s.V1ObjectMeta(
                name=self.slug,
                annotations=self.target.path_annotations(self._health_path()),
            ),
            spec=k8s.V1IngressSpec(
                ingress_class_name=self.target.ingress_class_name,
                rules=[k8s.V1IngressRule(http=k8s.V1HTTPIngressRuleValue(paths=paths))],
            ),
        )

    def _host_ingress_manifest(self) -> k8s.V1Ingress:
        backend = k8s.V1IngressBackend(
            service=k8s.V1IngressServiceBackend(
                name=self.slug, port=k8s.V1ServiceBackendPort(number=80)
            )
        )
        return k8s.V1Ingress(
            metadata=k8s.V1ObjectMeta(
                name=f"{self.slug}-host",
                annotations=self.target.host_annotations(self._health_path()),
            ),
            spec=k8s.V1IngressSpec(
                ingress_class_name=self.target.ingress_class_name,
                rules=[k8s.V1IngressRule(
                    host=self.app_hostname,
                    http=k8s.V1HTTPIngressRuleValue(paths=[
                        k8s.V1HTTPIngressPath(path="/", path_type="Prefix", backend=backend)
                    ]),
                )],
            ),
        )

    def _health_path(self) -> str:
        return HOST_MODE_HEALTH_CHECK_PATH if self.host_mode else "/"

    def _apis(self):
        return connect_target(self.target)

    def _wait_for_rollout(self, apis):
        deadline = time.monotonic() + ROLLOUT_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            deployment = apis.apps.read_namespaced_deployment(self.slug, self.namespace)
            if _rollout_complete(deployment):
                logger.info(f"Deployment {self.slug}: rollout complete")
                return
            status = deployment.status
            logger.info(
                f"Deployment {self.slug}: {(status and status.updated_replicas) or 0} updated, "
                f"{(status and status.available_replicas) or 0} available, "
                f"{(status and status.replicas) or 0} total"
            )
            time.sleep(ROLLOUT_POLL_INTERVAL_SECONDS)
        raise RolloutFailed(
            f"Deployment {self.slug} had no available replicas after {ROLLOUT_TIMEOUT_SECONDS}s.\n"
            + self._rollout_diagnostics(apis)
        )

    def _rollout_diagnostics(self, apis) -> str:
        lines = []
        try:
            for pod in apis.core.list_namespaced_pod(self.namespace, label_selector=f"app={self.slug}").items:
                for container_status in pod.status.container_statuses or []:
                    described = _describe_container_state(container_status.state)
                    if described:
                        lines.append(f"{pod.metadata.name}/{container_status.name}: {described}")
            for event in apis.core.list_namespaced_event(self.namespace).items:
                if event.type == "Warning":
                    lines.append(f"event {event.reason}: {event.message}")
        except Exception as e:
            lines.append(f"could not harvest pod diagnostics: {e}")
        return "\n".join(lines)[:MAX_FAILURE_MESSAGE_CHARS]

def _describe_container_state(state) -> str:
    if state is None:
        return ""
    if state.waiting:
        return f"{state.waiting.reason}: {state.waiting.message}"
    if state.terminated:
        return f"terminated {state.terminated.reason} (exit {state.terminated.exit_code})"
    return ""


EKSDeployer = K8sDeployer

__all__ = [
    "K8S_RUNTIME_REFS", "ClusterTarget", "EKSDeployer", "K8sApis", "K8sDeployer", "K8sTargetUnavailable",
    "_find_group_alb_arn", "cluster_name_from_arn", "connect_target", "delete_runtime_resources",
    "k8s_apis", "namespace_for", "runtime_refs_for",
]
