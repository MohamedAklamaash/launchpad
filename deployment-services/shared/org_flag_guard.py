"""Startup guard for turning ORGS_ENABLED back off in a service that mirrors org data.

With the flag on, an org admin can create an infrastructure, and the mirrored
`Infrastructure.user` is that admin. The flag-off checks treat `user` as the owner, so a
rollback would hand the admin owner-only powers and lock out the real owner. The mirror
does not record who created a row, so the guard checks what it can see: an infrastructure
whose org has a Membership row with a non-owner role (kept after removal, since a removed
admin still created rows). Rolling back in that state is unsupported and the service
refuses to start.
"""
import logging
import sys

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.utils import OperationalError, ProgrammingError

from shared.enums.org_role import OrgRole
from shared.management_commands import is_non_serving_command

logger = logging.getLogger(__name__)


def enforce_flag_off_safety(service_name: str) -> None:
    if settings.ORGS_ENABLED or is_non_serving_command(sys.argv):
        return
    infrastructure = apps.get_model("api", "Infrastructure")
    membership = apps.get_model("api", "Membership")
    try:
        org_ids = infrastructure.objects.values("organization_id")
        offending = (
            membership.objects.filter(organization_id__in=org_ids)
            .exclude(role=OrgRole.OWNER)
            .values("organization_id")
            .distinct()
            .count()
        )
    except (OperationalError, ProgrammingError):
        logger.info("org flag guard skipped: tables not available yet")
        return
    if offending:
        raise ImproperlyConfigured(
            f"ORGS_ENABLED is off for {service_name}, but {offending} org(s) that own "
            "infrastructure have admin, developer or viewer members. Under the legacy checks "
            "an infrastructure's creator is treated as its owner, which would mis-authorize "
            "org-era rows. Turning the flag back off after org members exist is unsupported: "
            "set ORGS_ENABLED=true (the default), or remove the non-owner memberships by hand "
            "first."
        )
