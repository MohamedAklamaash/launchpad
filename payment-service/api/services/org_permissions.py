import logging
import uuid

from api.models.membership import Membership
from django.conf import settings
from shared.services.org_role_cache import (
    evict_cached_role,
    get_cached_role,
    set_cached_role,
)

logger = logging.getLogger(__name__)


def _canonical_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


class OrgPermissions:

    @staticmethod
    def get_role(user, org_id):
        if not settings.ORGS_ENABLED or not org_id:
            return None

        org_id = _canonical_uuid(org_id)
        if org_id is None:
            return None

        token_org_id = _canonical_uuid(getattr(user, "org_id", None))
        if not token_org_id or token_org_id != org_id:
            return None

        account_id = getattr(user, "account_id", None)
        if not account_id:
            return None

        return OrgPermissions._resolve_role(org_id, str(account_id))

    @staticmethod
    def _resolve_role(org_id, account_id):
        hit, cached_role = get_cached_role(org_id, account_id)
        if hit:
            return cached_role

        role = OrgPermissions._role_from_db(org_id, account_id)
        set_cached_role(org_id, account_id, role)
        return role

    @staticmethod
    def _role_from_db(org_id, account_id):
        membership = Membership.objects.active().filter(
            organization_id=org_id, account_id=account_id,
        ).first()
        return membership.role if membership else None

    @staticmethod
    def evict(org_id, account_id) -> None:
        evict_cached_role(org_id, account_id)
