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
        return Infrastructure.objects.filter(
            Q(id=infra_id) &
            (Q(user_id=user_id) | Q(invited_users__id=user_id))
        ).exists()

    def upsert_infrastructure(self, infra_data: dict):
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
        if infra_data.get("region"):
            defaults["region"] = infra_data["region"]
        if infra_data.get("provider_identity") is not None:
            defaults["provider_identity"] = infra_data["provider_identity"]
        if "code" in infra_data:
            defaults["code"] = infra_data["code"]
        if "is_cloud_authenticated" in infra_data:
            defaults["is_cloud_authenticated"] = infra_data["is_cloud_authenticated"]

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
                    defaults["organization_id"] = personal_org_id(user_id)
                if incoming_organization_id:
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
