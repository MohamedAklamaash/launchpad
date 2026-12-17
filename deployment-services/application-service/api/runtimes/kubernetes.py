"""Real deploys to a Kubernetes cluster reached through infrastructure-service's broker (GKE, AKS, or a
cluster the customer brings): build through api/builds (Cloud Build / ACR Tasks in the customer's account
for GKE/AKS; a BYO cluster has no in-account builder, so its builds need LEGACY_PLATFORM_BUILDER_ENABLED),
push with the brokered registry credential (registry_login), then the cloud-neutral K8sDeployer. No Launchpad AWS session and no
cloud SDK: everything cluster-specific comes from the target data (cluster_targets.json).

Logs, sleep, wake and metrics run on the same Kubernetes objects: pod logs, the Deployment's replica
count, and metrics-server (metrics.k8s.io) when the cluster has it.
"""
import logging
import re
import time

from kubernetes.client.rest import ApiException
from shared.errors.deploy_errors import sanitize_deploy_error

from api.common.naming import app_slug, image_ref, image_tag, require_k8s_safe_slug
from api.k8s.deployer import K8sDeployer, connect_target
from api.k8s.targets import ClusterTarget, app_namespace
from api.models.environment import Environment

logger = logging.getLogger(__name__)

METRICS_GROUP, METRICS_VERSION = "metrics.k8s.io", "v1beta1"
METRICS_SERVER_MISSING = "metrics_server_not_installed"
METRICS_GRANT_MISSING = "role_missing_metrics_grant"
NOT_REPORTED_BY_CLUSTER = "not_reported_by_cluster"
_CPU_UNITS = {"n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}
_MEMORY_UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "k": 1e3, "M": 1e6, "G": 1e9, "": 1.0}
_QUANTITY = re.compile(r"^(\d+(?:\.\d+)?)([A-Za-z]*)$")


def parse_cpu_cores(quantity: str) -> float:
    match = _QUANTITY.match(str(quantity or "").strip())
    if not match or match.group(2) not in _CPU_UNITS:
        return 0.0
    return float(match.group(1)) * _CPU_UNITS[match.group(2)]


def parse_memory_bytes(quantity: str) -> float:
    match = _QUANTITY.match(str(quantity or "").strip())
    if not match or match.group(2) not in _MEMORY_UNITS:
        return 0.0
    return float(match.group(1)) * _MEMORY_UNITS[match.group(2)]


def _image(environment, application, tag: str, digest: str | None) -> str:
    ref = image_ref(environment.ecr_repository_url, application.name, tag)
    return f"{ref.rsplit(':', 1)[0]}@{digest}" if digest else ref


def _active_environment(application):
    """The cluster an app's objects live in: enough for logs, sleep, wake and metrics."""
    environment = Environment.objects.filter(infrastructure=application.infrastructure).first()
    if environment is None or environment.status != "ACTIVE":
        status = environment.status if environment else "MISSING"
        raise ValueError(f"Infrastructure is not active. Current status: {status}")
    if not environment.cluster_arn:
        raise ValueError("This infrastructure has no Kubernetes cluster yet")
    return environment


def _environment(application):
    """What a deploy needs on top: somewhere to push the image."""
    environment = _active_environment(application)
    if not environment.ecr_repository_url:
        raise ValueError(
            "This cluster has no container registry: re-run the onboarding script with LAUNCHPAD_REGISTRY, "
            "LAUNCHPAD_REGISTRY_USERNAME and LAUNCHPAD_REGISTRY_PASSWORD"
        )
    return environment


def _url(application, refs: dict) -> str | None:
    if refs.get("public_url"):
        return refs["public_url"]
    address = refs.get("public_address")
    return f"http://{address}/{app_slug(application.name)}" if address else None


class BrokeredKubernetesRuntime:
    label = "Kubernetes"

    def _apply(self, application, environment, image: str) -> str | None:
        created = []
        deployer = K8sDeployer(None, application, environment)
        try:
            refs = deployer.deploy(image, created)
        except Exception:
            for _, ref in reversed(created):
                try:
                    deployer.delete_object(ref)
                except Exception as cleanup_error:
                    logger.error(f"Failed to clean up {ref.get('kind')} {ref.get('name')}: {cleanup_error}")
            raise
        return _url(application, refs)

    def deploy(self, service, application) -> str | None:
        tag = resolved_sha = image_digest = build_id = build_task_id = None
        try:
            environment = _environment(application)
            tag = image_tag(application)
            service._enforce_build_budgets(application)
            concurrency_key = service._build_concurrency_key(application)
            try:
                handle = service._start_platform_build(application)
                build_id, resolved_sha = handle.build_id, handle.sha
                build_task_id = application.build_task_id
                result = service._wait_for_platform_build(application, handle)
                resolved_sha, image_digest = result.resolved_sha, result.image_digest
            finally:
                service._release_build_concurrency_slot(concurrency_key)
            tag = service._pinned_image_tag(application, resolved_sha)

            application.status = "DEPLOYING"
            application.save(update_fields=["status"])
            service._abort_if_exited(application)
            url = self._apply(application, environment, _image(environment, application, tag, image_digest))

            application.deployment_url = url
            application.status = "ACTIVE"
            application.error_message = None
            application.save(update_fields=["deployment_url", "status", "error_message"])
            service._record_deployment(
                application, image_tag=tag, resolved_sha=resolved_sha, status="SUCCEEDED", triggered_by="DEPLOY",
                image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
            )
            logger.info(f"Application {application.name} deployed to its Kubernetes cluster at {url}")
            return url
        except Exception as e:
            logger.exception(f"Deployment failed for application {application.name}")
            application.status = "FAILED"
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=["status", "error_message"])
            if tag:
                service._record_deployment(
                    application, image_tag=tag, resolved_sha=resolved_sha, status="FAILED", triggered_by="DEPLOY",
                    image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
                )
            raise

    def _objects(self, application):
        environment = _active_environment(application)
        infra = application.infrastructure
        slug = require_k8s_safe_slug(application.name)
        target = ClusterTarget.for_infrastructure(None, infra, environment, slug_for_logs=slug)
        return environment, slug, app_namespace(application, slug), target

    def sleep(self, application) -> None:
        """Scale the app's Deployment to zero; the Service and Ingress stay, so the URL answers again on wake."""
        _, slug, namespace, target = self._objects(application)
        with connect_target(target) as apis:
            current = apis.apps.read_namespaced_deployment(slug, namespace)
            replicas = (current.spec.replicas if current and current.spec else None) or 1
            apis.apps.patch_namespaced_deployment(slug, namespace, {"spec": {"replicas": 0}})
        application.is_sleeping = True
        application.desired_count = replicas
        application.status = "SLEEPING"
        application.save(update_fields=["is_sleeping", "desired_count", "status"])
        logger.info(f"Application {application.name} put to sleep (saved replicas: {replicas})")

    def wake(self, application) -> None:
        _, slug, namespace, target = self._objects(application)
        replicas = application.desired_count if application.desired_count > 0 else 1
        with connect_target(target) as apis:
            apis.apps.patch_namespaced_deployment(slug, namespace, {"spec": {"replicas": replicas}})
        application.is_sleeping = False
        application.status = "ACTIVE"
        application.save(update_fields=["is_sleeping", "status"])
        logger.info(f"Application {application.name} woken (replicas: {replicas})")

    def logs(self, application, *, container, minutes):
        from api.services.runtime_logs_service import (
            CALL_DEADLINE_SECONDS,
            RuntimeLogsService,
        )

        environment = _active_environment(application)
        return RuntimeLogsService()._tail_eks(
            None, application, environment, application.infrastructure, container, minutes, False,
            time.monotonic() + CALL_DEADLINE_SECONDS,
        )

    def metrics(self, application, *, time_range, start, end, period):
        """Current CPU and memory of the app's pods from metrics-server, as one point at the end of the
        window, relative to the app's limits. Request metrics need an ingress controller's own metrics
        and are not reported."""
        from api.services.app_metrics_service import (
            ALB_KEYS,
            CPU_MEM_KEYS,
            _build_result,
        )

        _, slug, namespace, target = self._objects(application)
        unavailable = {key: NOT_REPORTED_BY_CLUSTER for key in ALB_KEYS}
        series = {}
        try:
            with connect_target(target) as apis:
                pods = apis.custom.list_namespaced_custom_object(
                    METRICS_GROUP, METRICS_VERSION, namespace, "pods", label_selector=f"app={slug}",
                )
        except ApiException as e:
            reason = METRICS_SERVER_MISSING if e.status == 404 else METRICS_GRANT_MISSING if e.status == 403 else f"k8s-{e.status}"
            unavailable.update({key: reason for key in CPU_MEM_KEYS})
            return _build_result(time_range, period, application.infrastructure.compute_type, series, unavailable)
        cpu_cores = memory_bytes = 0.0
        app_container = f"{slug}-app"
        for pod in (pods or {}).get("items") or []:
            for container in pod.get("containers") or []:
                if container.get("name") != app_container:
                    continue
                usage = container.get("usage") or {}
                cpu_cores += parse_cpu_cores(usage.get("cpu"))
                memory_bytes += parse_memory_bytes(usage.get("memory"))
        cpu_limit = float(application.alloted_cpu or 0.25)
        memory_limit = float(application.alloted_memory or 0.5) * 2**30
        stamp = end.isoformat()
        series["cpu_percent"] = [{"t": stamp, "v": round(100.0 * cpu_cores / cpu_limit, 2)}]
        series["memory_percent"] = [{"t": stamp, "v": round(100.0 * memory_bytes / memory_limit, 2)}]
        return _build_result(time_range, period, application.infrastructure.compute_type, series, unavailable)

    def rollback(self, service, application, target) -> str | None:
        environment = _environment(application)
        original = (application.alloted_cpu, application.alloted_memory, application.port)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        application.status = "DEPLOYING"
        application.save(update_fields=["status"])
        try:
            service._abort_if_exited(application)
            url = self._apply(
                application, environment, _image(environment, application, target.image_tag, target.image_digest),
            )
        except Exception:
            application.alloted_cpu, application.alloted_memory, application.port = original
            raise
        application.deployment_url = url
        application.status = "ACTIVE"
        application.error_message = None
        application.save(update_fields=[
            "alloted_cpu", "alloted_memory", "port", "deployment_url", "status", "error_message",
        ])
        return url

