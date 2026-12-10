import hashlib
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass

from aws.alb import ALBClient
from aws.container_config import (
    HOST_MODE_HEALTH_CHECK_PATH,
    generate_nginx_config,
    inject_routing_envs,
)
from aws.eks import EKSClient, assume_deploy_role, cluster_name_from_arn
from kubernetes import client as k8s
from kubernetes.client.rest import ApiException
from shared.k8s.client import k8s_api_client
from shared.k8s.token import mint_eks_token
from shared.mode import is_dev_mode

from api.common.envs.application import app_config
from api.common.host_url import (
    HostUrlNotAvailable,
    build_app_hostname,
    infra_host_ready,
)
from api.common.naming import require_k8s_safe_slug
from api.mock import mock_k8s

logger = logging.getLogger(__name__)

INGRESS_CLASS_NAME = "launchpad-alb"
NGINX_IMAGE = (
    "public.ecr.aws/nginx/nginx@sha256:"
    "8f755514b13901f9dc92627c363552ecfedc2e7e13fa36471e5bf0d4188cf21c"
)
NGINX_PORT = 18080
NGINX_UID = 101
NGINX_CACHE_DIR = "/var/cache/nginx"
NGINX_CONFIG_HASH_ANNOTATION = "launchpad.dev/nginx-config-sha256"
SIDECAR_CPU_MILLI = 100
SIDECAR_MEMORY_MI = 128
SIDECAR_RESOURCES = {"cpu": f"{SIDECAR_CPU_MILLI}m", "memory": f"{SIDECAR_MEMORY_MI}Mi"}
ROLLOUT_TIMEOUT_SECONDS = 600
ROLLOUT_POLL_INTERVAL_SECONDS = 10
MAX_FAILURE_MESSAGE_CHARS = 4000
ORDERED_DELETE_KINDS = ("ingress", "service", "deployment", "configmap", "namespace")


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


@dataclass(frozen=True, slots=True)
class K8sApis:
    core: object
    apps: object
    networking: object


def namespace_for(slug: str) -> str:
    return f"app-{slug}"


def runtime_refs_for(slug: str) -> dict:
    return {
        "runtime": "eks",
        "namespace": namespace_for(slug),
        "configmap": f"{slug}-nginx",
        "deployment": slug,
        "service": slug,
        "ingress": slug,
        "host_ingress": f"{slug}-host",
    }


@contextmanager
def k8s_apis(session, infrastructure, cluster_name: str, config=None):
    dev_mode = is_dev_mode(app_config.mode)
    is_mock = bool(getattr(infrastructure, "is_mock", False))
    if is_mock and not dev_mode:
        raise ValueError("Refusing real Kubernetes access against a mock infrastructure")
    if dev_mode and not is_mock:
        raise ValueError("Refusing mock Kubernetes access against a real infrastructure")

    cluster = EKSClient(session, config=config).describe_cluster(cluster_name)
    if is_mock:
        yield mock_k8s.get_mock_apis(str(infrastructure.id))
        return

    region = session.region_name
    deploy_session = assume_deploy_role(session, infrastructure.code, cluster_name, region, config=config)

    def mint():
        return mint_eks_token(deploy_session, cluster_name, region)

    with k8s_api_client(
        infrastructure,
        app_config.mode,
        endpoint=cluster["endpoint"],
        ca_data=cluster["ca_data"],
        token=mint(),
        token_provider=mint,
    ) as api:
        yield K8sApis(
            core=k8s.CoreV1Api(api),
            apps=k8s.AppsV1Api(api),
            networking=k8s.NetworkingV1Api(api),
        )


def delete_runtime_resources(session, infrastructure, environment, refs: dict):
    with k8s_apis(session, infrastructure, cluster_name_from_arn(environment.cluster_arn)) as apis:
        host_ingress_name = refs.get("host_ingress")
        if host_ingress_name:
            delete_object(apis, {"kind": "ingress", "namespace": refs.get("namespace"), "name": host_ingress_name})
        for kind in ORDERED_DELETE_KINDS:
            name = refs.get(kind)
            if name:
                delete_object(apis, {"kind": kind, "namespace": refs.get("namespace"), "name": name})


def delete_object(apis, ref: dict):
    kind, name = ref["kind"], ref["name"]
    namespace = ref.get("namespace")
    deleters = {
        "ingress": lambda: apis.networking.delete_namespaced_ingress(name, namespace),
        "service": lambda: apis.core.delete_namespaced_service(name, namespace),
        "deployment": lambda: apis.apps.delete_namespaced_deployment(name, namespace),
        "configmap": lambda: apis.core.delete_namespaced_config_map(name, namespace),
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


class EKSDeployer:
    def __init__(self, session, application, environment):
        self.session = session
        self.application = application
        self.infrastructure = application.infrastructure
        self.environment = environment
        self.slug = require_k8s_safe_slug(application.name)
        self.namespace = namespace_for(self.slug)
        self.cluster_name = cluster_name_from_arn(environment.cluster_arn)
        self.host_mode, self.app_hostname, self.host_reason = self._resolve_host_routing()

    def _resolve_host_routing(self) -> tuple:
        from django.conf import settings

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
        if not self.environment.alb_dns:
            return False, "eks_alb_not_discovered"
        try:
            elbv2 = self.session.client("elbv2")
            lb_arn = _find_group_alb_arn(elbv2, self.environment.alb_dns)
            if lb_arn is None:
                return False, "eks_alb_live_check_failed"

            alb = ALBClient(self.session)
            https_listener_arn = alb.get_listener_arn(lb_arn, port=443)
            if not https_listener_arn:
                return False, "eks_https_listener_not_applied"
        except Exception:
            logger.warning(
                "EKS host-mode live check failed for %s (deploying in path mode)",
                self.slug, exc_info=True,
            )
            return False, "eks_alb_live_check_failed"
        return True, None

    def _alb_subnet_cidrs(self) -> list:
        try:
            ec2 = self.session.client("ec2")
            response = ec2.describe_subnets(Filters=[
                {"Name": "vpc-id", "Values": [self.environment.vpc_id]},
                {"Name": "tag:Type", "Values": ["public"]},
            ])
        except Exception:
            logger.exception(
                "Could not resolve public subnets for vpc %s; the ingress policy for %s will "
                "not admit the load balancer", self.environment.vpc_id, self.slug,
            )
            return []
        return [s["CidrBlock"] for s in response.get("Subnets", []) if s.get("CidrBlock")]

    def deploy(self, image_uri: str, created_resources: list) -> dict:
        if self.host_mode:
            live_ready, live_reason = self._verify_eks_https_listener()
            if not live_ready:
                logger.warning(
                    "EKS host-mode live check failed for %s: %s (deploying in path mode)",
                    self.slug, live_reason,
                )
                self.host_mode, self.app_hostname, self.host_reason = False, None, live_reason

        refs = runtime_refs_for(self.slug)
        self.application.runtime_refs = refs
        self.application.save(update_fields=["runtime_refs"])
        with self._apis() as apis:
            self._record(created_resources, "namespace", self._ensure_namespace(apis))
            self._record(created_resources, "configmap", self._apply_config_map(apis))
            self._record(created_resources, "deployment", self._apply_deployment(apis, image_uri))
            self._record(created_resources, "service", self._apply_service(apis))
            self._record(created_resources, "ingress", self._apply_ingress(apis))
            if self.host_mode:
                self._record(created_resources, "ingress", self._apply_host_ingress(apis))
            elif self.application.host_route_applied:
                delete_object(apis, {"kind": "ingress", "namespace": self.namespace, "name": f"{self.slug}-host"})
            self._wait_for_rollout(apis)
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

    def _ensure_namespace(self, apis) -> str:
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
                metadata=k8s.V1ObjectMeta(name="allow-serving-port"),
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
                type="ClusterIP",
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

    def _security_context(self, run_as_user: int | None = None) -> k8s.V1SecurityContext:
        return k8s.V1SecurityContext(
            allow_privilege_escalation=False,
            capabilities=k8s.V1Capabilities(drop=["ALL"]),
            run_as_user=run_as_user,
            run_as_group=run_as_user,
            run_as_non_root=True if run_as_user else None,
        )

    def _deployment_manifest(self, image_uri: str) -> k8s.V1Deployment:
        app_container = k8s.V1Container(
            name=f"{self.slug}-app",
            image=image_uri,
            ports=[k8s.V1ContainerPort(container_port=self.application.port)],
            env=self._app_env(),
            resources=k8s.V1ResourceRequirements(
                requests=self._app_resources(), limits=self._app_resources()
            ),
            security_context=self._security_context(),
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
                replicas=1,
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
            k8s.V1HTTPIngressPath(path=path, path_type="ImplementationSpecific", backend=backend)
            for path in (f"/{self.slug}", f"/{self.slug}/*")
        ]
        return k8s.V1Ingress(
            metadata=k8s.V1ObjectMeta(
                name=self.slug,
                annotations={
                    "alb.ingress.kubernetes.io/listen-ports": '[{"HTTP": 80}]',
                    "alb.ingress.kubernetes.io/healthcheck-path": (
                        HOST_MODE_HEALTH_CHECK_PATH if self.host_mode else "/"
                    ),
                    "alb.ingress.kubernetes.io/success-codes": "200-499",
                },
            ),
            spec=k8s.V1IngressSpec(
                ingress_class_name=INGRESS_CLASS_NAME,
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
                annotations={
                    "alb.ingress.kubernetes.io/listen-ports": '[{"HTTPS": 443}]',
                    "alb.ingress.kubernetes.io/healthcheck-path": (
                        HOST_MODE_HEALTH_CHECK_PATH if self.host_mode else "/"
                    ),
                    "alb.ingress.kubernetes.io/success-codes": "200-499",
                },
            ),
            spec=k8s.V1IngressSpec(
                ingress_class_name=INGRESS_CLASS_NAME,
                rules=[k8s.V1IngressRule(
                    host=self.app_hostname,
                    http=k8s.V1HTTPIngressRuleValue(paths=[
                        k8s.V1HTTPIngressPath(path="/", path_type="Prefix", backend=backend)
                    ]),
                )],
            ),
        )

    def _apis(self):
        return k8s_apis(self.session, self.infrastructure, self.cluster_name)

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
