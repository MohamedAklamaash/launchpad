from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from shared.metrics.ops import (
    OpsGauge,
    amqp_consumer_gauges,
    amqp_dead_letter_depths,
    count_by,
    metrics_view,
    redis_lengths,
)
from shared.ratelimit.budget import _redis

from api.common.envs.application import app_config
from api.messaging.consumers.org_events import OrgEventConsumer
from api.models.application import Application
from api.models.deployment import Deployment
from api.services.deployment_queue import DeploymentQueue

LOG_STREAMS_KEY = "concurrency:log_streams:global"


def _recent_deployments():
    since = timezone.now() - timedelta(hours=1)
    return count_by(Deployment.objects.filter(created_at__gte=since), "status", "triggered_by")


def _deploy_queues():
    queues = (
        DeploymentQueue.QUEUE_NAME, DeploymentQueue.PROCESSING_QUEUE,
        DeploymentQueue.DELAYED_QUEUE, DeploymentQueue.DLQ_NAME,
    )
    return redis_lengths(DeploymentQueue.get_redis(), queues)


def _open_log_streams():
    return [((), float(_redis().get(LOG_STREAMS_KEY) or 0))]


def gauges():
    return [
        OpsGauge("applications", "Applications by status", ("status",),
                 lambda: count_by(Application.objects.all(), "status")),
        OpsGauge("deployments_last_hour", "Deployments recorded in the last hour", ("status", "triggered_by"),
                 _recent_deployments),
        OpsGauge("redis_queue_length", "Jobs in a Redis work queue", ("queue",), _deploy_queues),
        OpsGauge("log_streams_open", "Open SSE log streams across all workers", (), _open_log_streams),
        OpsGauge("amqp_dead_letters", "Messages waiting in a dead-letter queue", ("queue",),
                 lambda: amqp_dead_letter_depths(app_config.rabbitmq_url, [OrgEventConsumer.QUEUE_NAME])),
        *amqp_consumer_gauges(settings.SERVICE_NAME, _redis),
    ]


metrics_view = metrics_view(gauges)
