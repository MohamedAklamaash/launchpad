import json
import logging
import uuid
from dataclasses import dataclass

from .converge import converge_platform_dns
from .producer import clear_reconcile_dedup

logger = logging.getLogger(__name__)

PERMANENT_BOTOCORE_ERROR_CODES = frozenset({"InvalidChangeBatch", "InvalidInput"})


class MalformedReconcileMessage(ValueError):
    pass


class PermanentReconcileError(RuntimeError):
    pass


def parse_reconcile_message(body: bytes) -> tuple[str, int]:
    try:
        payload = json.loads(body)
        infra_id = payload["infrastructure_id"]
        attempt = int(payload.get("attempt", 0))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise MalformedReconcileMessage(f"malformed reconcile message: {body!r}") from exc

    try:
        uuid.UUID(str(infra_id))
    except (ValueError, AttributeError, TypeError) as exc:
        raise MalformedReconcileMessage(
            f"infrastructure_id is not a UUID: {infra_id!r}"
        ) from exc

    return str(infra_id), attempt


def converge_from_infra_id(infra_id: str, *, dev_mode: bool) -> None:
    clear_reconcile_dedup(infra_id)

    from api.models.infrastructure import Infrastructure
    infra = Infrastructure.objects.filter(id=infra_id).first()
    infra_is_mock = bool(infra.is_mock) if infra is not None else dev_mode

    try:
        converge_platform_dns(infra_id, infra_is_mock=infra_is_mock, dev_mode=dev_mode)
    except Exception as exc:
        from botocore.exceptions import ClientError
        if isinstance(exc, ClientError):
            code = exc.response.get("Error", {}).get("Code", "")
            if code in PERMANENT_BOTOCORE_ERROR_CODES:
                raise PermanentReconcileError(f"permanent Route53 error {code}: {exc}") from exc
        raise

    from api.services.host_readiness import publish_host_readiness
    publish_host_readiness(infra_id)


def process_reconcile_message(body: bytes, *, dev_mode: bool) -> None:
    infra_id, _attempt = parse_reconcile_message(body)
    converge_from_infra_id(infra_id, dev_mode=dev_mode)


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    action: str
    infra_id: str | None = None
    next_attempt: int | None = None
    reason: str | None = None


def handle_delivery(body: bytes, *, dev_mode: bool, max_attempts: int) -> DeliveryOutcome:
    from .naming import InvalidDnsRecordError
    from .route53_client import MockRealMismatch, PlatformDnsMisconfigured

    try:
        infra_id, attempt = parse_reconcile_message(body)
    except MalformedReconcileMessage:
        logger.error("platform DNS reconcile message malformed — discarding: %r", body)
        return DeliveryOutcome(action="discard")

    try:
        converge_from_infra_id(infra_id, dev_mode=dev_mode)
        return DeliveryOutcome(action="ack")
    except (InvalidDnsRecordError, MockRealMismatch, PlatformDnsMisconfigured, PermanentReconcileError):
        logger.exception(
            "platform DNS reconcile for %s rejected — discarding: %r", infra_id, body,
        )
        return DeliveryOutcome(action="discard")
    except Exception:
        logger.exception(
            "platform DNS reconcile for %s failed (attempt %d)", infra_id, attempt,
        )
        if attempt + 1 >= max_attempts:
            return DeliveryOutcome(
                action="dlq", infra_id=infra_id, next_attempt=attempt,
                reason="max reconcile attempts exceeded",
            )
        return DeliveryOutcome(action="retry", infra_id=infra_id, next_attempt=attempt + 1)
