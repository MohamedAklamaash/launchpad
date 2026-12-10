import logging
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Q
from shared.enums.orchestrator import ComputeType
from shared.utils.org_id import personal_org_id

from api.common.host_url import is_valid_dns_label
from api.models.infrastructure import Infrastructure
from api.models.user import User

logger = logging.getLogger(__name__)


class InfrastructureRepository:
    def get_infrastructure(self, infra_id):
        try:
            return Infrastructure.objects.get(id=infra_id)
        except Infrastructure.DoesNotExist:
            return None

    def delete_infrastructure(self, infra_id) -> bool:
        """Drop a materialized infrastructure row on an infrastructure.deleted event.
        Idempotent: a no-op (returns False) if the row is already gone."""
        deleted, _ = Infrastructure.objects.filter(id=infra_id).delete()
        return deleted > 0

    @staticmethod
    def _canonical_organization_id(value):
        if not value:
            return None
        try:
            return str(uuid.UUID(str(value)))
        except (ValueError, TypeError):
            logger.error("upsert_infrastructure: rejecting malformed organization_id in event payload")
            return None

    def is_user_authorized(self, infra_id: str, user_id: str) -> bool:
        """Check if user owns or is invited to the infrastructure."""
        return Infrastructure.objects.filter(
            Q(id=infra_id) &
            (Q(user_id=user_id) | Q(invited_users__id=user_id))
        ).exists()

    def upsert_infrastructure(self, infra_data: dict):
        """
        Idempotent upsert for Infrastructure rows received from RabbitMQ events.

        Two consumers handling the same infra id can both see no row and both insert; the
        loser's IntegrityError is retried once so it re-reads the winner's row and applies
        its own state as an update instead of dropping the event.
        """
        try:
            return self._upsert_once(infra_data)
        except IntegrityError:
            logger.warning(
                "upsert_infrastructure: concurrent write conflict, retrying once",
                extra={"infra_id": str(infra_data.get("id"))},
            )
            return self._upsert_once(infra_data)

    def _upsert_once(self, infra_data: dict):
        infra_id = infra_data.get("id")
        if not infra_id:
            raise ValueError("Infrastructure ID is required for upsert")

        user_id = infra_data.get("user_id")
        if not user_id:
            raise ValueError("user_id is required for upsert")

        # Owner not synced yet (event ordering) or the infra is stale (its owner was never
        # synced / already removed). Either way this is an expected read-model condition — the
        # consumer retries it (bounded) then discards; a WARNING is enough, not an ERROR.
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            logger.warning(
                "upsert_infrastructure: owner not in local DB yet — deferring (user sync lag or stale infra)",
                extra={"infra_id": str(infra_id), "user_id": str(user_id)},
            )
            raise

        defaults = {
            "user": user,
            "name": infra_data.get("name") or "",
            "cloud_provider": infra_data.get("cloud_provider") or "",
            "max_cpu": float(infra_data.get("max_cpu") or 0),
            "max_memory": float(infra_data.get("max_memory") or 0),
        }
        if infra_data.get("compute_type") in ComputeType.values:
            defaults["compute_type"] = infra_data["compute_type"]
        if "metadata" in infra_data:
            defaults["metadata"] = infra_data["metadata"]
        if "code" in infra_data:
            defaults["code"] = infra_data["code"]
        if "is_cloud_authenticated" in infra_data:
            defaults["is_cloud_authenticated"] = infra_data["is_cloud_authenticated"]

        # dns_label is minted once upstream and never changes (Infrastructure.mint_dns_label)
        # — write-once here too. R4 (security review): a stored non-null value that
        # disagrees with the incoming payload is refused and logged, never overwritten —
        # this field feeds directly into every hostname app-service builds
        # (api/common/host_url.py), so a forged or buggy event carrying a different label
        # must not be able to silently repoint it. A payload that omits it (an older
        # producer, or a race before the label was minted upstream) leaves the stored value
        # untouched either way.
        incoming_dns_label = infra_data.get("dns_label")
        if incoming_dns_label and not is_valid_dns_label(incoming_dns_label):
            logger.error(
                "upsert_infrastructure: rejecting malformed dns_label in event payload",
                extra={"infra_id": str(infra_id), "dns_label": incoming_dns_label},
            )
            incoming_dns_label = None

        incoming_organization_id = self._canonical_organization_id(infra_data.get("organization_id"))
        incoming_is_mock = bool(infra_data.get("is_mock", False))

        try:
            with transaction.atomic():
                existing = (
                    Infrastructure.objects.select_for_update()
                    .filter(id=infra_id)
                    .first()
                )
                defaults["is_mock"] = (existing.is_mock if existing else False) or incoming_is_mock
                if not incoming_organization_id and (
                    existing is None or existing.organization_id is None
                ):
                    # An older producer's event carries no organization_id; the column is
                    # NOT NULL, so fall back to the owner's personal org (what
                    # infrastructure-service stamps with the flag off).
                    defaults["organization_id"] = personal_org_id(user_id)
                if incoming_organization_id:
                    # Write-once like dns_label: org authorization compares this against the
                    # caller's token org, so a forged or buggy later event must not be able
                    # to move an infrastructure into a different org.
                    if existing is None or existing.organization_id is None:
                        defaults["organization_id"] = incoming_organization_id
                    elif str(existing.organization_id) != incoming_organization_id:
                        logger.error(
                            "upsert_infrastructure: refusing to overwrite an already-set "
                            "organization_id with a different value",
                            extra={
                                "infra_id": str(infra_id),
                                "stored_organization_id": str(existing.organization_id),
                                "incoming_organization_id": incoming_organization_id,
                            },
                        )
                if incoming_dns_label:
                    if existing is None or existing.dns_label is None:
                        defaults["dns_label"] = incoming_dns_label
                    elif existing.dns_label != incoming_dns_label:
                        logger.error(
                            "upsert_infrastructure: refusing to overwrite an already-set "
                            "dns_label with a different value",
                            extra={
                                "infra_id": str(infra_id),
                                "stored_dns_label": existing.dns_label,
                                "incoming_dns_label": incoming_dns_label,
                            },
                        )
                if existing:
                    for field, value in defaults.items():
                        setattr(existing, field, value)
                    existing.save()
                    infra, created = existing, False
                else:
                    # A stale read-model row can still occupy this (user, name) slot when a
                    # prior infra with the same name was deleted upstream but that delete never
                    # reached this service (no infrastructure.deleted consumer). infra-service is
                    # the source of truth and enforces unique (user, name), so any same-(user, name)
                    # row with a different id is stale — drop it before materializing the
                    # authoritative event, otherwise the create hits the unique constraint and the
                    # event is discarded, leaving app creation permanently broken for this infra.
                    Infrastructure.objects.filter(
                        user_id=user_id, name=defaults["name"]
                    ).exclude(id=infra_id).delete()
                    infra = Infrastructure.objects.create(id=infra_id, **defaults)
                    created = True
            action = "created" if created else "updated"
            logger.info(
                f"Infrastructure {action} in local DB",
                extra={"infra_id": str(infra_id), "user_id": str(user_id)},
            )
            return infra, created
        except IntegrityError as exc:
            logger.exception(
                "IntegrityError during infrastructure upsert",
                extra={"infra_id": str(infra_id), "user_id": str(user_id), "error": str(exc)},
            )
            raise
