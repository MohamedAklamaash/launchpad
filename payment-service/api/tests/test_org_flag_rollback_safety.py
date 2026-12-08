"""Turning ORGS_ENABLED back off after org members exist is unsupported: the legacy billing
gate treats Infrastructure.user_id as the owner, which is the creating admin for org-era
rows. The startup guard refuses to boot, and exempts non-serving management commands."""
import uuid

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from shared.org_flag_guard import enforce_flag_off_safety

pytestmark = pytest.mark.django_db


def _org_with_infra():
    from api.models.infrastructure import Infrastructure
    from api.models.organization import Organization

    org = Organization.objects.create(id=uuid.uuid4(), owner_account_id=uuid.uuid4(), version=1)
    Infrastructure.objects.create(id=uuid.uuid4(), user_id=uuid.uuid4(), organization_id=org.id)
    return org


def _member(org, role, *, removed=False):
    from api.models.membership import Membership

    Membership.objects.create(
        organization=org, account_id=uuid.uuid4(), role=role, version=1,
        removed_at=timezone.now() if removed else None,
    )


def _guard():
    enforce_flag_off_safety("payment-service")


@pytest.mark.parametrize("role", ["admin", "developer", "viewer"])
def test_flag_off_refuses_to_start_when_an_infra_org_has_a_non_owner_member(settings, role):
    org = _org_with_infra()
    _member(org, role)
    settings.ORGS_ENABLED = False
    with pytest.raises(ImproperlyConfigured, match="ORGS_ENABLED=true"):
        _guard()


def test_removed_non_owner_member_still_blocks_a_rollback(settings):
    org = _org_with_infra()
    _member(org, "admin", removed=True)
    settings.ORGS_ENABLED = False
    with pytest.raises(ImproperlyConfigured, match="unsupported"):
        _guard()


def test_flag_off_starts_when_only_owners_exist(settings):
    org = _org_with_infra()
    _member(org, "owner")
    settings.ORGS_ENABLED = False
    _guard()


def test_flag_on_never_blocks_startup(settings):
    org = _org_with_infra()
    _member(org, "admin")
    settings.ORGS_ENABLED = True
    _guard()


@pytest.mark.parametrize("command", ["migrate", "makemigrations", "check", "shell"])
def test_non_serving_commands_are_exempt(settings, monkeypatch, command):
    org = _org_with_infra()
    _member(org, "admin")
    settings.ORGS_ENABLED = False
    monkeypatch.setattr("sys.argv", ["manage.py", command])
    _guard()
