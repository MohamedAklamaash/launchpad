import logging
import sys

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.utils import OperationalError, ProgrammingError

logger = logging.getLogger(__name__)

SCHEMA_COMMANDS = {"migrate", "makemigrations", "showmigrations", "sqlmigrate"}


def enforce_flag_off_safety() -> None:
    if settings.ORGS_ENABLED or SCHEMA_COMMANDS & set(sys.argv):
        return
    from api.models.infrastructure import Infrastructure

    try:
        offending = Infrastructure.objects.filter(created_by_non_owner_under_orgs=True).count()
    except (OperationalError, ProgrammingError):
        logger.info("org flag guard skipped: infrastructure table not available yet")
        return
    if offending:
        raise ImproperlyConfigured(
            f"ORGS_ENABLED is off but {offending} infrastructure(s) were created by a non-owner "
            "org member, or sit in an org whose ownership was transferred, while it was on. Their creator would become the owner under the legacy "
            "checks. Turning the flag back off after flag-on creates is unsupported; re-enable "
            "ORGS_ENABLED, or reassign these rows by hand first."
        )
