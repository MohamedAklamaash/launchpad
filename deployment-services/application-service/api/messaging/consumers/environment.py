import json
import logging
import uuid

from api.common.envs.application import app_config
from api.models import Application, Database, Environment, Infrastructure
from django.core.exceptions import ObjectDoesNotExist
from django.db import OperationalError, connection, transaction
from shared.enums.orchestrator import ComputeType
from shared.resilience import ResilientPikaConsumer

logger = logging.getLogger(__name__)


class EnvironmentEventConsumer:
    EXCHANGE_NAME = "infrastructure.events"
    ROUTING_KEY = "environment.updated"
    QUEUE_NAME = "application-service.environment-events"

    MAX_RETRIES = 3

    def __init__(self):
        self._retry_counts: dict = {}
        self.consumer = ResilientPikaConsumer(
            url=app_config.rabbitmq_url,
            exchange=self.EXCHANGE_NAME,
            queue=self.QUEUE_NAME,
            routing_key=self.ROUTING_KEY,
            name="application-service-environment-consumer",
            prefetch_count=1,
        )

    def callback(self, ch, method, properties, body):
        correlation_id = (
            properties.correlation_id
            if properties and properties.correlation_id
            else str(uuid.uuid4())
        )
        log = logger.getChild("environment_event")

        try:
            event = json.loads(body)
        except json.JSONDecodeError as exc:
            log.exception(
                "JSON decode failed — discarding unparseable message",
                extra={"correlation_id": correlation_id, "error": str(exc)},
            )
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            return

        payload = event.get("payload", {})
        env_id = payload.get("id") or payload.get("environment_id")
        infra_id = payload.get("infrastructure_id")

        log.info(
            "Received environment.updated event",
            extra={
                "correlation_id": correlation_id,
                "environment_id": env_id,
                "infrastructure_id": infra_id,
                "status": payload.get("status"),
            },
        )

        if not env_id or not infra_id:
            log.warning(
                "environment event missing required fields — discarding",
                extra={"correlation_id": correlation_id, "payload_keys": sorted(payload)},
            )
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            return

        try:
            connection.close()

            if not Infrastructure.objects.filter(id=infra_id).exists():
                retry_count = self._retry_counts.get(env_id, 0)

                if retry_count >= self.MAX_RETRIES:
                    log.error(
                        "Infrastructure still not found after max retries — discarding",
                        extra={"correlation_id": correlation_id, "infrastructure_id": infra_id, "retries": retry_count},
                    )
                    self._retry_counts.pop(env_id, None)
                    ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                else:
                    self._retry_counts[env_id] = retry_count + 1
                    delay = min(2 ** retry_count, 5)
                    log.warning(
                        "Infrastructure not found yet — NACKing with requeue (attempt %d/%d, delay %ds)",
                        retry_count + 1, self.MAX_RETRIES, delay,
                        extra={"correlation_id": correlation_id, "infrastructure_id": infra_id},
                    )
                    ch.connection.sleep(delay)
                    ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
                return

            with transaction.atomic():
                env, created = Environment.objects.update_or_create(
                    id=env_id,
                    defaults={
                        "infrastructure_id": infra_id,
                        "status": payload.get("status", "PENDING"),
                        "vpc_id": payload.get("vpc_id"),
                        "cluster_arn": payload.get("cluster_arn"),
                        "alb_arn": payload.get("alb_arn"),
                        "alb_dns": payload.get("alb_dns"),
                        "alb_security_group_id": payload.get("alb_security_group_id"),
                        "target_group_arn": payload.get("target_group_arn"),
                        "ecr_repository_url": payload.get("ecr_repository_url"),
                        "ecs_task_execution_role_arn": payload.get("ecs_task_execution_role_arn"),
                        "build_project": payload.get("build_project"),
                        "build_source_bucket": payload.get("build_source_bucket"),
                        "build_log_group": payload.get("build_log_group"),
                        "app_domain": payload.get("app_domain"),
                        "origin_verify_secret": payload.get("origin_verify_secret"),
                    }
                )
                self._move_app_urls_to_app_domain(env)
                compute_type = payload.get("compute_type")
                if compute_type in ComputeType.values:
                    Infrastructure.objects.filter(id=infra_id).exclude(
                        compute_type=compute_type
                    ).update(compute_type=compute_type)

                if "databases" in payload:
                    self._reconcile_databases(env, payload["databases"])

            log.info(
                f"Environment {'created' if created else 'updated'} successfully — ACKing",
                extra={"correlation_id": correlation_id, "environment_id": env_id},
            )
            self._retry_counts.pop(env_id, None)
            ch.basic_ack(delivery_tag=method.delivery_tag)

        except Exception as exc:
            transient = isinstance(exc, (ObjectDoesNotExist, OperationalError))
            if not transient:
                log.exception(
                    "Error persisting environment event — NACKing without requeue (permanent)",
                    extra={"correlation_id": correlation_id, "environment_id": env_id,
                           "infrastructure_id": infra_id, "error": str(exc)},
                )
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                return

            retry_count = self._retry_counts.get(env_id, 0)
            if retry_count >= self.MAX_RETRIES:
                log.exception(
                    "Error persisting environment event — max retries exceeded, discarding",
                    extra={"correlation_id": correlation_id, "environment_id": env_id, "error": str(exc)},
                )
                self._retry_counts.pop(env_id, None)
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            else:
                self._retry_counts[env_id] = retry_count + 1
                delay = min(2 ** retry_count, 30)
                log.exception(
                    "Error persisting environment event — NACKing with requeue (attempt %d/%d, delay %ds)",
                    retry_count + 1, self.MAX_RETRIES, delay,
                    extra={"correlation_id": correlation_id, "environment_id": env_id, "error": str(exc)},
                )
                ch.connection.sleep(delay)
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)

    @staticmethod
    def _move_app_urls_to_app_domain(env):
        """Apps deployed before the CDN existed keep a stored http://<alb_dns>/<slug> URL; once the
        environment has its app domain that URL no longer answers (the ALB admits only the CDN)."""
        if not env.app_domain or not env.alb_dns:
            return
        old_prefix = f"http://{env.alb_dns}/"
        for app in Application.objects.filter(
            infrastructure_id=env.infrastructure_id, deployment_url__startswith=old_prefix,
        ):
            app.deployment_url = f"https://{env.app_domain}/{app.deployment_url[len(old_prefix):]}"
            app.save(update_fields=["deployment_url"])

    def _reconcile_databases(self, env, databases: list):
        incoming_ids = {str(d["id"]) for d in databases if d.get("id")}
        Database.objects.filter(environment=env).exclude(id__in=incoming_ids).delete()
        for d in databases:
            if not d.get("id"):
                continue
            Database.objects.update_or_create(
                id=d["id"],
                defaults={
                    "environment": env,
                    "name": d.get("name", ""),
                    "engine": d.get("engine", ""),
                    "host": d.get("host"),
                    "port": d.get("port"),
                    "secret_arn": d.get("secret_arn"),
                    "status": d.get("status", "PENDING"),
                },
            )

    def start(self):
        self.consumer.start(self.callback)

    def stop(self):
        self.consumer.stop()

    def close(self):
        self.stop()
