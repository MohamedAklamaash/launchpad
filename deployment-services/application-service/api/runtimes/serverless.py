"""Real serverless-container runtime (Cloud Run, Container Apps), one class for every provider.

Every provider call is an allowlisted operation run by infrastructure-service's broker
(api/runtimes/broker.py); this side never holds a cloud credential and never builds a provider
request. URLs, service references and revisions come from the provider's response, never
fabricated. Beta, mock-verified, and selected only when the provider is listed in
REAL_PROVISIONING_PROVIDERS (api/runtimes/registry.py).
"""
import logging

from django.conf import settings
from django.db import transaction
from shared.errors.deploy_errors import sanitize_deploy_error

from api.build_commands import runtime_command
from api.common.naming import app_slug, image_ref
from api.models.environment import Environment
from api.runtimes import broker

logger = logging.getLogger(__name__)

REQUIRED_ENVIRONMENT_FIELDS = ("cluster_arn", "ecr_repository_url")
CPU_CHOICES = (0.25, 0.5, 1, 2, 4)
LOG_LINES = 200
REQUEST_SERIES = "request_count"



def _cpu(value) -> str:
    cpu = min(CPU_CHOICES, key=lambda choice: abs(choice - float(value or 0.25)))
    return f"{cpu:g}"


class ServerlessRuntime:
    def __init__(self, label):
        self.label = label

    def _environment(self, application):
        environment = Environment.objects.filter(infrastructure=application.infrastructure, status="ACTIVE").first()
        if environment is None:
            raise ValueError("Infrastructure environment is not ACTIVE")
        missing = [f for f in REQUIRED_ENVIRONMENT_FIELDS if not getattr(environment, f)]
        if missing:
            raise ValueError(f"Environment is missing required fields: {', '.join(missing)}")
        return environment

    def build_image(self, service, application, environment) -> tuple:
        service._enforce_build_budgets(application)
        concurrency_key = service._build_concurrency_key(application)
        try:
            handle = service._start_platform_build(application)
            result = service._wait_for_platform_build(application, handle)
        finally:
            service._release_build_concurrency_slot(concurrency_key)
        record = {
            "image_tag": service._pinned_image_tag(application, result.resolved_sha),
            "resolved_sha": result.resolved_sha, "image_digest": result.image_digest,
            "build_id": handle.build_id, "build_task_id": application.build_task_id,
        }
        return handle.destination, record

    def _deploy_params(self, application, image, *, cpu, memory, port) -> dict:
        envs = application.envs if isinstance(application.envs, dict) else {}
        return {
            "service": app_slug(application.name),
            "image": image,
            "port": int(port),
            "cpu": _cpu(cpu),
            "memory_mib": max(128, round(float(memory) * 1024)),
            "max_instances": int(getattr(settings, "SERVERLESS_MAX_INSTANCES", 3)),
            "env": {str(k): str(v) for k, v in envs.items()},
            "secret_env": {},
            "args": runtime_command(application) or [],
        }

    def _apply(self, application, image, *, cpu, memory, port) -> dict:
        application.status = "DEPLOYING"
        application.save(update_fields=["status"])
        return broker.run_operation(
            application.infrastructure_id, "deploy",
            self._deploy_params(application, image, cpu=cpu, memory=memory, port=port),
        )

    def _activate(self, application, result) -> str:
        url, service_ref = result.get("url"), result.get("service_ref")
        if not url:
            raise ValueError(f"{self.label} reported no URL for {application.name}")
        application.deployment_url = url
        application.service_arn = service_ref
        application.status = "ACTIVE"
        application.error_message = None
        application.save(update_fields=["deployment_url", "service_arn", "status", "error_message"])
        return url

    def deploy(self, service, application) -> str:
        record = {"image_tag": None, "resolved_sha": None, "image_digest": None, "build_id": None, "build_task_id": None}
        try:
            environment = self._environment(application)
            image, record = self.build_image(service, application, environment)
            result = self._apply(application, image, cpu=application.alloted_cpu,
                                 memory=application.alloted_memory, port=application.port)
            with transaction.atomic():
                url = self._activate(application, result)
                service._record_deployment(application, status="SUCCEEDED", triggered_by="DEPLOY", **record)
            logger.info(f"{self.label} application {application.name} deployed at {url}")
            return url
        except Exception as e:
            application.status = "FAILED"
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=["status", "error_message"])
            if record.get("build_id"):
                service._record_deployment(application, status="FAILED", triggered_by="DEPLOY", **record)
            raise

    def rollback(self, service, application, target) -> str:
        environment = self._environment(application)
        image = image_ref(environment.ecr_repository_url, application.name, target.image_tag)
        result = self._apply(application, image, cpu=target.cpu, memory=target.memory, port=target.port)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        application.save(update_fields=["alloted_cpu", "alloted_memory", "port"])
        return self._activate(application, result)

    def sleep(self, application) -> None:
        broker.run_operation(application.infrastructure_id, "sleep", {"service": app_slug(application.name)})
        application.is_sleeping = True
        application.status = "SLEEPING"
        application.save(update_fields=["is_sleeping", "status"])

    def wake(self, application) -> None:
        broker.run_operation(application.infrastructure_id, "wake", {"service": app_slug(application.name)})
        application.is_sleeping = False
        application.status = "ACTIVE"
        application.save(update_fields=["is_sleeping", "status"])

    def logs(self, application, *, container, minutes):
        from api.services.runtime_logs_service import LogsResult

        result = broker.run_operation(
            application.infrastructure_id, "logs",
            {"service": app_slug(application.name), "lines": LOG_LINES},
        )
        events = [
            {"timestamp": entry.get("timestamp"), "message": str(entry.get("message") or "")}
            for entry in (result.get("entries") or [])
        ]
        events.reverse()
        infra = application.infrastructure
        return LogsResult(
            events=events, next_cursor=None, container=container, compute_type=infra.compute_type,
            infra_id=infra.id, window_start_ms=None, window_end_ms=None, event_count=len(events),
            total_bytes=sum(len(e["message"]) for e in events), truncated=len(events) >= LOG_LINES,
        )

    def metrics(self, application, *, time_range, start, end, period):
        from api.services.app_metrics_service import SERIES_KEYS, _build_result

        result = broker.run_operation(application.infrastructure_id, "metrics", {
            "service": app_slug(application.name),
            "since": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "until": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        points = [
            {"t": p.get("timestamp"), "v": round(float(p.get("value") or 0), 2)}
            for p in (result.get("points") or []) if p.get("timestamp")
        ]
        unavailable = {key: "not_reported_by_provider" for key in SERIES_KEYS if key != REQUEST_SERIES}
        return _build_result(time_range, period, application.infrastructure.compute_type,
                             {REQUEST_SERIES: points}, unavailable)

    def map_domain(self, application, hostname: str) -> dict:
        return broker.run_operation(
            application.infrastructure_id, "domain", {"service": app_slug(application.name), "domain": hostname},
        )
