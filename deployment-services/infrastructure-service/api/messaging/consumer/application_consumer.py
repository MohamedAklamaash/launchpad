import json
import logging
import threading

from api.models import Application
from django.db import connection
from shared.resilience import ResilientPikaConsumer

logger = logging.getLogger(__name__)

QUEUE_NAME = "infrastructure-service.application-events"
ROUTING_KEYS = ("application.created", "application.updated", "application.deleted")


class ApplicationEventConsumer:
    """Keeps infrastructure-service's Application mirror in step with application-service."""

    def __init__(self, rabbitmq_url):
        self.consumer = ResilientPikaConsumer(
            url=rabbitmq_url,
            exchange="application_events",
            queue=QUEUE_NAME,
            routing_key=ROUTING_KEYS,
            name="infra-service-application-consumer",
            prefetch_count=1,
        )

    def callback(self, ch, method, properties, body):
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            logger.error("Application event JSON decode failed — discarding")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            return

        routing_key = method.routing_key
        try:
            connection.close()
            if routing_key == 'application.created':
                Application.objects.update_or_create(
                    id=data['id'],
                    defaults={
                        'infrastructure_id': data['infrastructure_id'],
                        'name': data['name'],
                        'user_id': data['user_id'],
                        'alloted_cpu': data.get('alloted_cpu', 0.0),
                        'alloted_memory': data.get('alloted_memory', 0.0),
                    },
                )
                logger.info(f"Synced application created: {data['id']}")
            elif routing_key == 'application.updated':
                Application.objects.filter(id=data['id']).update(
                    name=data['name'],
                    infrastructure_id=data['infrastructure_id'],
                    alloted_cpu=data.get('alloted_cpu', 0.0),
                    alloted_memory=data.get('alloted_memory', 0.0),
                )
                logger.info(f"Synced application updated: {data['id']}")
            elif routing_key == 'application.deleted':
                Application.objects.filter(id=data['id']).delete()
                logger.info(f"Synced application deleted: {data['id']}")
            ch.basic_ack(delivery_tag=method.delivery_tag)
        except KeyError as e:
            logger.error(f"Malformed application event ({routing_key}) — discarding: {e}")
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        except Exception:
            logger.exception(f"Error processing application event ({routing_key}) — requeueing")
            ch.connection.sleep(1)
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
    
    def start(self):
        self.consumer.start(self.callback)

    def stop(self):
        self.consumer.stop()


def start_application_event_consumer(rabbitmq_url):
    consumer = ApplicationEventConsumer(rabbitmq_url)
    thread = threading.Thread(target=consumer.start, name="InfraApplicationEventConsumer", daemon=True)
    thread.start()
    return consumer
