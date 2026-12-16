from api.common.envs.application import app_config
from api.messaging.consumer.org_consumer import OrgEventConsumer
from api.models.database import Database
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.services.infra_queue import DESTROY_QUEUE, PROVISION_QUEUE, _redis
from api.services.platform_dns.producer import DNS_RECONCILE_DLQ_QUEUE
from django.conf import settings
from shared.metrics.ops import (
    OpsGauge,
    amqp_consumer_gauges,
    amqp_dead_letter_depths,
    count_by,
    metrics_view,
    redis_lengths,
)
from shared.ratelimit.budget import _redis as _shared_redis

DNS_RECONCILE_QUEUE = DNS_RECONCILE_DLQ_QUEUE.removesuffix(".dlq")


def gauges():
    return [
        OpsGauge("infrastructures", "Infrastructures by provider and compute type",
                 ("cloud_provider", "compute_type"),
                 lambda: count_by(Infrastructure.objects.all(), "cloud_provider", "compute_type")),
        OpsGauge("environments", "Environments by status", ("status",),
                 lambda: count_by(Environment.objects.all(), "status")),
        OpsGauge("databases", "Managed databases by status", ("status",),
                 lambda: count_by(Database.objects.all(), "status")),
        OpsGauge("redis_queue_length", "Jobs in a Redis work queue", ("queue",),
                 lambda: redis_lengths(_redis(), (PROVISION_QUEUE, DESTROY_QUEUE))),
        OpsGauge("amqp_dead_letters", "Messages waiting in a dead-letter queue", ("queue",),
                 lambda: amqp_dead_letter_depths(
                     app_config.rabbitmq_url, [OrgEventConsumer.QUEUE_NAME, DNS_RECONCILE_QUEUE],
                 )),
        *amqp_consumer_gauges(settings.SERVICE_NAME, _shared_redis),
    ]


ops_metrics_view = metrics_view(gauges)
