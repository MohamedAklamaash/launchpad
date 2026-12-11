import logging
import os

from api.common.envs.application import app_config
from django.conf import settings
from shared.resilience import ResilientPikaProducer

logger = logging.getLogger(__name__)

DNS_RECONCILE_EXCHANGE = "platform_dns.events"
DNS_RECONCILE_ROUTING_KEY = "platform_dns.reconcile"
DNS_RECONCILE_QUEUE = "infrastructure-service.platform-dns-writer"

MAX_RECONCILE_ATTEMPTS = int(os.environ.get("PLATFORM_DNS_MAX_RECONCILE_ATTEMPTS", "5"))
DNS_RECONCILE_DLQ_QUEUE = "infrastructure-service.platform-dns-writer.dlq"
DNS_RECONCILE_DLQ_ROUTING_KEY = "platform_dns.reconcile.dlq"

_COALESCE_WINDOW_SECONDS = 20


def _dedup_key(infra_id: str) -> str:
    return f"platform_dns:reconcile_pending:{infra_id}"


_producer: ResilientPikaProducer | None = None


def _get_producer() -> ResilientPikaProducer:
    global _producer
    if _producer is None:
        _producer = ResilientPikaProducer(
            url=app_config.rabbitmq_url,
            exchange=DNS_RECONCILE_EXCHANGE,
            name="platform-dns-reconcile-producer",
        )
    return _producer


def clear_reconcile_dedup(infrastructure_id) -> None:
    try:
        import redis
        client = redis.Redis(
            host=settings.REDIS_HOST, port=settings.REDIS_PORT,
            username=settings.REDIS_USERNAME, password=settings.REDIS_PASSWORD, db=settings.REDIS_DB,
            decode_responses=True, socket_timeout=2, socket_connect_timeout=2,
        )
        client.delete(_dedup_key(str(infrastructure_id)))
    except Exception:
        logger.warning(
            "platform DNS reconcile dedup clear failed for %s", infrastructure_id, exc_info=True,
        )


def request_dns_reconcile(infrastructure_id, *, coalesce: bool = True) -> None:
    from api.services.platform_dns.legacy import platform_dns_enabled

    infra_id = str(infrastructure_id)
    if not platform_dns_enabled():
        logger.debug("platform DNS is off (legacy); no reconcile for %s", infra_id)
        return

    if coalesce:
        try:
            import redis
            client = redis.Redis(
                host=settings.REDIS_HOST, port=settings.REDIS_PORT,
                username=settings.REDIS_USERNAME, password=settings.REDIS_PASSWORD, db=settings.REDIS_DB,
                decode_responses=True, socket_timeout=2, socket_connect_timeout=2,
            )
            if not client.set(_dedup_key(infra_id), "1", nx=True, ex=_COALESCE_WINDOW_SECONDS):
                logger.debug("platform DNS reconcile for %s coalesced (already pending)", infra_id)
                return
        except Exception:
            logger.warning(
                "platform DNS reconcile dedup check failed for %s; publishing anyway",
                infra_id, exc_info=True,
            )

    producer = _get_producer()
    try:
        producer.connect()
        producer.declare_queue(queue=DNS_RECONCILE_QUEUE, routing_key=DNS_RECONCILE_ROUTING_KEY)
    except Exception:
        logger.warning("platform DNS reconcile producer connect failed for %s", infra_id, exc_info=True)
    producer.publish(DNS_RECONCILE_ROUTING_KEY, {"infrastructure_id": infra_id, "attempt": 0})
    logger.info("platform DNS reconcile requested for %s", infra_id)


def republish_reconcile_with_attempt(infrastructure_id, attempt: int) -> None:
    infra_id = str(infrastructure_id)
    producer = _get_producer()
    try:
        producer.connect()
    except Exception:
        logger.warning("platform DNS reconcile retry publish connect failed for %s", infra_id, exc_info=True)
    producer.publish(DNS_RECONCILE_ROUTING_KEY, {"infrastructure_id": infra_id, "attempt": attempt})
    logger.warning("platform DNS reconcile for %s republished (attempt %d)", infra_id, attempt)


def declare_dlq(rabbitmq_url: str) -> None:
    import pika

    parameters = pika.URLParameters(rabbitmq_url)
    connection = pika.BlockingConnection(parameters)
    try:
        channel = connection.channel()
        channel.exchange_declare(exchange=DNS_RECONCILE_EXCHANGE, exchange_type="topic", durable=True)
        channel.queue_declare(queue=DNS_RECONCILE_DLQ_QUEUE, durable=True)
        channel.queue_bind(
            queue=DNS_RECONCILE_DLQ_QUEUE, exchange=DNS_RECONCILE_EXCHANGE,
            routing_key=DNS_RECONCILE_DLQ_ROUTING_KEY,
        )
    finally:
        connection.close()


def publish_to_dlq(infrastructure_id, attempt: int, reason: str) -> None:
    infra_id = str(infrastructure_id)
    producer = _get_producer()
    try:
        producer.connect()
    except Exception:
        logger.warning("platform DNS DLQ publish connect failed for %s", infra_id, exc_info=True)
    producer.publish(DNS_RECONCILE_DLQ_ROUTING_KEY, {
        "infrastructure_id": infra_id, "attempt": attempt, "reason": reason,
    })
    logger.error(
        "platform DNS reconcile for %s moved to DLQ after %d attempt(s): %s",
        infra_id, attempt, reason,
    )
