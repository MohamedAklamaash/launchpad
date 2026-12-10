import logging

from django.db import IntegrityError, transaction
from shared.enums.user_role import UserRole

from api.models.user import User as UserModel

logger = logging.getLogger(__name__)


class PendingInvitedInfrastructure(Exception):
    def __init__(self, missing):
        self.missing = missing
        super().__init__(f"invited infrastructures not yet materialized: {missing}")


class UserRepository:
    def get_user(self, user_id):
        try:
            return UserModel.objects.get(id=user_id)
        except UserModel.DoesNotExist:
            return None

    def upsert_user(self, user_data: dict):
        user_id = user_data.get("id")
        if not user_id:
            raise ValueError("User ID is required for upsert operation")

        defaults = {k: v for k, v in user_data.items() if k not in ("id", "infra_id", "roles")}

        try:
            with transaction.atomic():
                user, created = UserModel.objects.update_or_create(
                    id=user_id,
                    defaults=defaults,
                )
        except IntegrityError as exc:
            logger.exception(
                "IntegrityError during user upsert",
                extra={"user_id": str(user_id), "error": str(exc)},
            )
            raise

        action = "created" if created else "updated"
        logger.info(
            f"User {action} in local DB",
            extra={"user_id": str(user_id), "email": user_data.get("email")},
        )

        missing = self._link_invited_infrastructures(user, user_data)
        if missing:
            raise PendingInvitedInfrastructure(missing)
        return user, created

    @staticmethod
    def _link_invited_infrastructures(user, user_data: dict) -> list:
        infra_ids = user_data.get("infra_id", [])
        if not (infra_ids and user_data.get("invited_by")):
            return []
        from api.models.infrastructure import Infrastructure
        from api.models.infrastructure_user_role import InfrastructureUserRole
        roles = user_data.get("roles") or {}
        missing = []
        for iid in infra_ids:
            infra = Infrastructure.objects.filter(id=iid).first()
            if infra:
                infra.invited_users.add(user)
                raw = roles.get(str(iid))
                role = raw if raw in UserRole.values else None
                edge, created = InfrastructureUserRole.objects.get_or_create(
                    infrastructure=infra,
                    user=user,
                    defaults={"role": role or UserRole.USER},
                )
                if not created and role and edge.role != role:
                    edge.role = role
                    edge.save(update_fields=["role"])
            else:
                missing.append(str(iid))
        return missing
