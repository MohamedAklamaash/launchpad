import logging
import uuid

from api.models.infrastructure import Infrastructure
from api.services.org_permissions import OrgPermissions
from django.conf import settings
from shared.authz.org_matrix import Capability, role_allows

logger = logging.getLogger(__name__)

__all__ = [
    "Capability",
    "find_infra_with_capability",
    "get_infra_with_capability",
    "has_org_capability",
    "org_infrastructures",
    "orgs_enabled",
    "require_org_capability",
    "require_token_org_capability",
    "token_org_id",
]

INSUFFICIENT_ROLE_MESSAGE = "Your organization role does not permit this action"


def orgs_enabled() -> bool:
    return bool(settings.ORGS_ENABLED)


def token_org_id(user):
    org_id = getattr(user, "org_id", None)
    return str(org_id) if org_id else None


def require_org_capability(user, resource, capability: Capability) -> str:
    org_id = getattr(resource, "organization_id", None)
    if org_id is None:
        logger.warning(
            "org authz: %s %s has no organization_id; refusing access",
            type(resource).__name__, getattr(resource, "pk", None),
        )
        raise LookupError("Resource not found")
    role = OrgPermissions.get_role(user, org_id)
    if role is None:
        raise LookupError("Resource not found")
    if not role_allows(role, capability):
        raise PermissionError(INSUFFICIENT_ROLE_MESSAGE)
    return role


def require_token_org_capability(user, capability: Capability) -> tuple[str, str]:
    org_id = token_org_id(user)
    role = OrgPermissions.get_role(user, org_id) if org_id else None
    if role is None:
        raise LookupError("Organization not found")
    if not role_allows(role, capability):
        raise PermissionError(INSUFFICIENT_ROLE_MESSAGE)
    return org_id, role


def has_org_capability(user, resource, capability: Capability) -> bool:
    try:
        require_org_capability(user, resource, capability)
    except (LookupError, PermissionError):
        return False
    return True


def get_infra_with_capability(user, infra_id, capability: Capability) -> Infrastructure:
    try:
        uuid.UUID(str(infra_id))
    except (ValueError, TypeError):
        raise LookupError("Infrastructure not found") from None
    infra = Infrastructure.objects.filter(id=infra_id).first()
    if infra is None:
        raise LookupError("Infrastructure not found")
    try:
        require_org_capability(user, infra, capability)
    except LookupError:
        raise LookupError("Infrastructure not found") from None
    return infra


def find_infra_with_capability(user, infra_id, capability: Capability):
    try:
        return get_infra_with_capability(user, infra_id, capability)
    except LookupError:
        return None


def org_infrastructures(user):
    org_id = token_org_id(user)
    if org_id is None or OrgPermissions.get_role(user, org_id) is None:
        return Infrastructure.objects.none()
    return Infrastructure.objects.filter(organization_id=org_id)
