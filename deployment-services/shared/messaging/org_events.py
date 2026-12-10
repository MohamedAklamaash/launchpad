import json
import logging
import uuid

from django.db import OperationalError, connection, transaction

from shared.enums.org_role import OrgRole
from shared.resilience import ResilientPikaConsumer
from shared.resilience.dead_letter import dead_letter

logger = logging.getLogger(__name__)

ORG_EVENTS_EXCHANGE = "org.events"
ORG_CREATED_ROUTING_KEY = "org.created"
ORG_MEMBERSHIP_CHANGED_ROUTING_KEY = "org.membership.changed"
ORG_MEMBERSHIP_REMOVED_ROUTING_KEY = "org.membership.removed"
ORG_INVITATION_ACCEPTED_ROUTING_KEY = "org.invitation.accepted"

ROLE_CARRYING_ROUTING_KEYS = (ORG_MEMBERSHIP_CHANGED_ROUTING_KEY, ORG_INVITATION_ACCEPTED_ROUTING_KEY)


class PendingOrganization(Exception):
    def __init__(self, organization_id):
        self.organization_id = organization_id
        super().__init__(f"organization not yet materialized: {organization_id}")


def find_rejection(routing_key, payload):
    if not isinstance(payload, dict):
        return "org event payload is not an object", {"routing_key": routing_key}

    organization_id = payload.get("organization_id")
    version = payload.get("version")
    if not organization_id or not isinstance(version, int):
        return (
            "org event missing/invalid organization_id or version",
            {"routing_key": routing_key, "payload": payload},
        )

    account_id = payload.get("account_id")
    if routing_key == ORG_CREATED_ROUTING_KEY:
        if not payload.get("owner_account_id"):
            return "org.created missing owner_account_id", {"organization_id": organization_id}
    elif routing_key in ROLE_CARRYING_ROUTING_KEYS:
        role = payload.get("role")
        previous_owner_version = payload.get("previous_owner_version")
        if previous_owner_version is not None and not isinstance(previous_owner_version, int):
            return (
                "org membership event carries a non-integer previous_owner_version",
                {"organization_id": organization_id},
            )
        if not account_id or role not in OrgRole.values:
            return (
                "org membership event missing account_id or carries an unrecognized role",
                {"organization_id": organization_id, "role": role},
            )
    elif routing_key == ORG_MEMBERSHIP_REMOVED_ROUTING_KEY:
        if not account_id:
            return "org.membership.removed missing account_id", {"organization_id": organization_id}
    else:
        return "unrecognized org.events routing key", {"routing_key": routing_key}
    return None


class OrgEventConsumer:
    EXCHANGE_NAME = ORG_EVENTS_EXCHANGE
    ROUTING_KEY = "org.#"
    QUEUE_NAME = ""
    MAX_RETRIES = 3
    repository_class = None
    permissions = None

    def __init__(self, rabbitmq_url: str):
        self.org_repo = self.repository_class()
        self._retry_counts: dict = {}
        self.consumer = ResilientPikaConsumer(
            url=rabbitmq_url,
            exchange=self.EXCHANGE_NAME,
            queue=self.QUEUE_NAME,
            routing_key=self.ROUTING_KEY,
            name=f"{self.QUEUE_NAME}-consumer",
            prefetch_count=1,
            dead_letter_queue=True,
        )

    @staticmethod
    def _is_transient(exc: Exception) -> bool:
        return isinstance(exc, OperationalError)

    def _dead_letter(self, ch, method, properties, body, reason: str) -> None:
        dead_letter(ch, method, properties, body, queue=self.QUEUE_NAME, reason=reason)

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
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            log.warning(
                "org event is not valid JSON",
                extra={"correlation_id": correlation_id, "error": str(exc)},
            )
            self._dead_letter(ch, method, properties, body, "unparseable JSON")
            return

        payload = event.get("payload", {}) if isinstance(event, dict) else None
        rejection = find_rejection(routing_key, payload)
        if rejection:
            message, extra = rejection
            log.warning(message, extra={"correlation_id": correlation_id, **extra})
            self._dead_letter(ch, method, properties, body, message)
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
                self.permissions.evict(organization_id, payload.get("owner_account_id"))
            else:
                self.permissions.evict(organization_id, account_id)
            for displaced_account_id in demoted or []:
                self.permissions.evict(organization_id, displaced_account_id)

            self._retry_counts.pop(retry_key, None)
            ch.basic_ack(delivery_tag=method.delivery_tag)

        except PendingOrganization as exc:
            retry_count = self._retry_counts.get(retry_key, 0)
            if retry_count >= self.MAX_RETRIES:
                self._retry_counts.pop(retry_key, None)
                self._dead_letter(
                    ch, method, properties, body,
                    f"organization not materialized after {self.MAX_RETRIES} retries",
                )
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
            if self._is_transient(exc):
                log.exception(
                    "transient error processing org event — requeueing",
                    extra={"correlation_id": correlation_id, "organization_id": organization_id},
                )
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
                return
            log.exception(
                "error processing org event",
                extra={
                    "correlation_id": correlation_id, "organization_id": organization_id,
                    "exc_type": type(exc).__name__,
                },
            )
            self._dead_letter(ch, method, properties, body, f"apply failed: {type(exc).__name__}")

    def start(self):
        self.consumer.start(self.callback)

    def stop(self):
        self.consumer.stop()

    def close(self):
        self.stop()
