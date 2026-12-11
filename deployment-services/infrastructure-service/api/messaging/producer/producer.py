import logging
import uuid
from datetime import datetime, timezone

from api.common.envs.application import app_config
from shared.resilience import ResilientPikaProducer

logger = logging.getLogger(__name__)


class InfraEventProducer:
    EXCHANGE_NAME = "infrastructure.events"
    ROUTING_KEY_INFRA_CREATED = "infrastructure.created"
    ROUTING_KEY_INFRA_UPDATED = "infrastructure.updated"
    ROUTING_KEY_INFRA_DELETED = "infrastructure.deleted"
    ROUTING_KEY_INFRA_USER_REMOVED = "infrastructure.user_removed"
    ROUTING_KEY_ENV_UPDATED = "environment.updated"
    ROUTING_KEY_HOST_READINESS_UPDATED = "infrastructure.host_readiness_updated"
    ROUTING_KEY_INFRA_EXITED = "infrastructure.exited"
    _APPLICATION_SERVICE_EXITED_QUEUE = "application-service.infra-exited-events"

    def __init__(self):
        self.producer = ResilientPikaProducer(
            url=app_config.rabbitmq_url,
            exchange=self.EXCHANGE_NAME,
            name="infra-service-producer",
        )

    def connect(self):
        try:
            self.producer.connect()
            try:
                self.producer.declare_queue(
                    queue=self._APPLICATION_SERVICE_EXITED_QUEUE,
                    routing_key=self.ROUTING_KEY_INFRA_EXITED,
                )
            except Exception:
                logger.warning(
                    "InfraEventProducer could not declare/bind %s (non-fatal)",
                    self._APPLICATION_SERVICE_EXITED_QUEUE, exc_info=True,
                )
            logger.info("InfraEventProducer connected to RabbitMQ")
        except Exception:
            logger.exception("Failed to connect InfraEventProducer")
            raise

    def publish_infra_created(
        self,
        user_id,
        infra_id,
        name=None,
        cloud_provider=None,
        compute_type=None,
        max_cpu=0,
        max_memory=0,
        code=None,
        is_cloud_authenticated=False,
        is_mock=False,
        invited_users=None,
        metadata=None,
        dns_label=None,
        organization_id=None,
        correlation_id=None,
        region=None,
        provider_identity=None,
    ):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_INFRA_CREATED,
            "payload": {
                "id": str(infra_id),
                "infra_id": str(infra_id),
                "user_id": str(user_id),
                "name": name,
                "cloud_provider": cloud_provider,
                "compute_type": compute_type,
                "max_cpu": max_cpu,
                "max_memory": max_memory,
                "code": code,
                "is_cloud_authenticated": is_cloud_authenticated,
                "is_mock": is_mock,
                "dns_label": dns_label,
                "organization_id": str(organization_id) if organization_id else None,
                "invited_users": invited_users or [],
                "metadata": {
                    k: v for k, v in (metadata or {}).items()
                    if k not in ("aws_access_key_id", "aws_secret_access_key", "aws_session_token")
                },
                "status": "active",
                "region": region,
                "provider_identity": provider_identity,
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 1, "correlation_id": cid},
        }

        logger.info(
            "Publishing infrastructure.created event",
            extra={
                "correlation_id": cid,
                "infra_id": str(infra_id),
                "user_id": str(user_id),
                "routing_key": self.ROUTING_KEY_INFRA_CREATED,
                "cloud_provider": cloud_provider,
            },
        )
        self.producer.publish(routing_key=self.ROUTING_KEY_INFRA_CREATED, body=event)
        logger.info(
            "Published infrastructure.created event",
            extra={"correlation_id": cid, "infra_id": str(infra_id)},
        )
    
    def publish_infrastructure_updated(
        self,
        user_id,
        infra_id,
        name=None,
        max_cpu=0,
        max_memory=0,
        correlation_id=None,
    ):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_INFRA_UPDATED,
            "payload": {
                "id": str(infra_id),
                "infra_id": str(infra_id),
                "user_id": str(user_id),
                "name": name,
                "max_cpu": max_cpu,
                "max_memory": max_memory,
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 1, "correlation_id": cid},
        }

        logger.info(
            "Publishing infrastructure.updated event",
            extra={
                "correlation_id": cid,
                "infra_id": str(infra_id),
                "user_id": str(user_id),
            },
        )
        self.producer.publish(routing_key=self.ROUTING_KEY_INFRA_UPDATED, body=event)
        logger.info(
            "Published infrastructure.updated event",
            extra={"correlation_id": cid, "infra_id": str(infra_id)},
        )
    
    def publish_infrastructure_deleted(self, user_id, infra_id, correlation_id=None):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_INFRA_DELETED,
            "payload": {
                "id": str(infra_id),
                "infra_id": str(infra_id),
                "user_id": str(user_id),
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 1, "correlation_id": cid},
        }
        logger.info(
            "Publishing infrastructure.deleted event",
            extra={"correlation_id": cid, "infra_id": str(infra_id), "user_id": str(user_id)},
        )
        self.producer.publish(routing_key=self.ROUTING_KEY_INFRA_DELETED, body=event)
        logger.info(
            "Published infrastructure.deleted event",
            extra={"correlation_id": cid, "infra_id": str(infra_id)},
        )

    def publish_infrastructure_user_removed(self, infra_id, removed_user_id, correlation_id=None):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_INFRA_USER_REMOVED,
            "payload": {
                "infra_id": str(infra_id),
                "user_id": str(removed_user_id),
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 1, "correlation_id": cid},
        }
        self.producer.publish(routing_key=self.ROUTING_KEY_INFRA_USER_REMOVED, body=event)
        logger.info(
            "Published infrastructure.user_removed event",
            extra={"correlation_id": cid, "infra_id": str(infra_id), "user_id": str(removed_user_id)},
        )

    def publish_environment_updated(
        self,
        infra_id,
        environment_id,
        status,
        compute_type=None,
        vpc_id=None,
        cluster_arn=None,
        alb_arn=None,
        alb_dns=None,
        alb_security_group_id=None,
        target_group_arn=None,
        ecr_repository_url=None,
        ecs_task_execution_role_arn=None,
        build_project=None,
        build_source_bucket=None,
        build_log_group=None,
        databases=None,
        correlation_id=None,
        app_domain=None,
        origin_verify_secret=None,
    ):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_ENV_UPDATED,
            "payload": {
                "id": str(environment_id),
                "environment_id": str(environment_id),
                "infrastructure_id": str(infra_id),
                "status": status,
                "compute_type": compute_type,
                "vpc_id": vpc_id,
                "cluster_arn": cluster_arn,
                "alb_arn": alb_arn,
                "alb_dns": alb_dns,
                "alb_security_group_id": alb_security_group_id,
                "target_group_arn": target_group_arn,
                "ecr_repository_url": ecr_repository_url,
                "ecs_task_execution_role_arn": ecs_task_execution_role_arn,
                "build_project": build_project,
                "build_source_bucket": build_source_bucket,
                "build_log_group": build_log_group,
                "app_domain": app_domain,
                "origin_verify_secret": origin_verify_secret,
                "databases": databases if databases is not None else [],
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 3, "correlation_id": cid},
        }

        logger.info(
            "Publishing environment.updated event",
            extra={
                "correlation_id": cid,
                "environment_id": str(environment_id),
                "infra_id": str(infra_id),
                "status": status,
            },
        )
        self.producer.publish(routing_key=self.ROUTING_KEY_ENV_UPDATED, body=event)

    def publish_host_readiness_updated(
        self,
        infra_id,
        version,
        dns_label=None,
        tls_status=None,
        dns_synced=False,
        https_ready=False,
        correlation_id=None,
    ):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_HOST_READINESS_UPDATED,
            "payload": {
                "infra_id": str(infra_id),
                "host_readiness_version": version,
                "dns_label": dns_label,
                "tls_status": tls_status,
                "dns_synced": bool(dns_synced),
                "https_ready": bool(https_ready),
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 1, "correlation_id": cid},
        }
        self.producer.publish(routing_key=self.ROUTING_KEY_HOST_READINESS_UPDATED, body=event)
        logger.info(
            "Published infrastructure.host_readiness_updated event",
            extra={
                "correlation_id": cid, "infra_id": str(infra_id),
                "tls_status": tls_status, "dns_synced": bool(dns_synced), "https_ready": bool(https_ready),
            },
        )

    def publish_infrastructure_exited(self, infra_id, exited_at, correlation_id=None):
        cid = correlation_id or str(uuid.uuid4())
        event = {
            "type": self.ROUTING_KEY_INFRA_EXITED,
            "payload": {
                "infra_id": str(infra_id),
                "exited_at": exited_at.isoformat() if hasattr(exited_at, "isoformat") else exited_at,
            },
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"version": 1, "correlation_id": cid},
        }
        self.producer.publish(routing_key=self.ROUTING_KEY_INFRA_EXITED, body=event)
        logger.info(
            "Published infrastructure.exited event",
            extra={"correlation_id": cid, "infra_id": str(infra_id)},
        )

    def close(self):
        self.producer.close()


infra_producer = InfraEventProducer()
