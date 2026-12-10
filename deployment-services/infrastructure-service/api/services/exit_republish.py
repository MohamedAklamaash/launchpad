import logging

logger = logging.getLogger(__name__)


def republish_all_exited_infrastructures() -> int:
    from api.messaging.producer.producer import infra_producer
    from api.models.infrastructure import Infrastructure

    infra_producer.connect()
    count = 0
    for infra in Infrastructure.objects.filter(exited_at__isnull=False).iterator():
        infra_producer.publish_infrastructure_exited(infra.id, infra.exited_at)
        count += 1
    return count
