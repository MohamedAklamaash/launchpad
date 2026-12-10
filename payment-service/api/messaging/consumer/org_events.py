import json
import logging
import uuid

from django.db import OperationalError, connection, transaction
from shared.resilience import ResilientPikaConsumer

from api.common.env.application import app_config
from api.messaging.consumer.org_event_validation import (
    ORG_CREATED_ROUTING_KEY,
    ROLE_CARRYING_ROUTING_KEYS,
    find_rejection,
)
from api.repositories.organization import OrganizationRepository, PendingOrganization
from api.services.org_permissions import OrgPermissions

logger = logging.getLogger(__name__)


class OrgEventConsumer:

    EXCHANGE_NAME = "org.events"
    ROUTING_KEY = "org.#"
    QUEUE_NAME = "payment-service.org-events"
    MAX_RETRIES = 3

    def __init__(self):
        self.org_repo = OrganizationRepository()
        self._retry_counts: dict = {}
        self.consumer = ResilientPikaConsumer(
            url=app_config.rabbitmq_url,
            exchange=self.EXCHANGE_NAME,
            queue=self.QUEUE_NAME,
            routing_key=self.ROUTING_KEY,
            name="payment-service-org-consumer",
            prefetch_count=1,
        )

    @staticmethod
    def _is_transient(exc: Exception) -> bool:
        return isinstance(exc, OperationalError)

    def callback(self, ch, method, properties, body):
        correlation_id = (
            properties.correlation_id
            if properties and properties.correlation_id
            else str(uuid.uuid4())
        )
        log = logger.getChild("org_event")
        routing_key = method.routing_key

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
        rejection = find_rejection(routing_key, payload)
        if rejection:
            message, extra = rejection
            log.warning(message, extra={"correlation_id": correlation_id, **extra})
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            return

        organization_id = payload["organization_id"]
        version = payload["version"]
        account_id = payload.get("account_id")
        retry_key = (routing_key, organization_id, account_id)

        try:
            connection.close()
            demoted = []
            with transaction.atomic():
                if routing_key == ORG_CREATED_ROUTING_KEY:
                    demoted = self.org_repo.apply_org_created(
                        organization_id, payload.get("owner_account_id"), version,
                    )
                elif routing_key in ROLE_CARRYING_ROUTING_KEYS:
                    demoted = self.org_repo.upsert_membership(
                        organization_id, account_id, payload.get("role"), version,
                        previous_owner_account_id=payload.get("previous_owner_account_id"),
                        previous_owner_version=payload.get("previous_owner_version"),
                    )
                else:
                    self.org_repo.remove_membership(organization_id, account_id, version)

            if routing_key == ORG_CREATED_ROUTING_KEY:
                OrgPermissions.evict(organization_id, payload.get("owner_account_id"))
            else:
                OrgPermissions.evict(organization_id, account_id)
            for displaced_account_id in demoted or []:
                OrgPermissions.evict(organization_id, displaced_account_id)

            self._retry_counts.pop(retry_key, None)
            ch.basic_ack(delivery_tag=method.delivery_tag)

        except PendingOrganization as exc:
            retry_count = self._retry_counts.get(retry_key, 0)
            if retry_count >= self.MAX_RETRIES:
                log.warning(
                    "organization still not materialized after max retries — giving up on this event",
                    extra={"correlation_id": correlation_id, "organization_id": exc.organization_id},
                )
                self._retry_counts.pop(retry_key, None)
                ch.basic_ack(delivery_tag=method.delivery_tag)
            else:
                self._retry_counts[retry_key] = retry_count + 1
                delay = min(2 ** retry_count, 5)
                log.info(
                    "organization not materialized yet — requeueing (attempt %d/%d, delay %ds)",
                    retry_count + 1, self.MAX_RETRIES, delay,
                    extra={"correlation_id": correlation_id, "organization_id": exc.organization_id},
                )
                ch.connection.sleep(delay)
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)

        except Exception as exc:
            transient = self._is_transient(exc)
            log.exception(
                "Error processing org event — %s",
                "NACKing with requeue (transient)" if transient else "NACKing without requeue (permanent)",
                extra={
                    "correlation_id": correlation_id, "organization_id": organization_id,
                    "error": str(exc), "exc_type": type(exc).__name__,
                },
            )
            ch.basic_nack(delivery_tag=method.delivery_tag, requeue=transient)

    def start(self):
        self.consumer.start(self.callback)

    def stop(self):
        self.consumer.stop()

    def close(self):
        self.stop()
