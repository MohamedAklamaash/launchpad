"""Turning ORGS_ENABLED back off after org members exist is unsupported: the legacy checks
treat Infrastructure.user as the owner, which is the creating admin for org-era rows. The
startup guard refuses to boot, and exempts non-serving management commands."""
import pytest
from django.core.exceptions import ImproperlyConfigured
from shared.org_flag_guard import enforce_flag_off_safety

from api.tests.org_authz_support import add_member, make_org, make_stack

pytestmark = pytest.mark.django_db


def _guard():
    enforce_flag_off_safety("application-service")


@pytest.mark.parametrize("role", ["admin", "developer", "viewer"])
def test_flag_off_refuses_to_start_when_an_infra_org_has_a_non_owner_member(settings, role):
    org = make_org()
    make_stack(organization=org)
    add_member(org, role)
    settings.ORGS_ENABLED = False
    with pytest.raises(ImproperlyConfigured, match="ORGS_ENABLED=true"):
        _guard()


def test_removed_non_owner_member_still_blocks_a_rollback(settings):
    org = make_org()
    make_stack(organization=org)
    add_member(org, "admin", removed=True)
    settings.ORGS_ENABLED = False
    with pytest.raises(ImproperlyConfigured, match="unsupported"):
        _guard()


def test_flag_off_starts_when_only_owners_exist(settings):
    org = make_org()
    make_stack(organization=org)
    add_member(org, "owner")
    settings.ORGS_ENABLED = False
    _guard()


def test_non_owner_in_an_org_without_infrastructure_does_not_block(settings):
    add_member(make_org(), "admin")
    make_stack(organization=make_org())
    settings.ORGS_ENABLED = False
    _guard()


def test_flag_on_never_blocks_startup(settings):
    org = make_org()
    make_stack(organization=org)
    add_member(org, "admin")
    settings.ORGS_ENABLED = True
    _guard()


@pytest.mark.parametrize("command", ["migrate", "makemigrations", "check", "shell"])
def test_non_serving_commands_are_exempt(settings, monkeypatch, command):
    org = make_org()
    make_stack(organization=org)
    add_member(org, "admin")
    settings.ORGS_ENABLED = False
    monkeypatch.setattr("sys.argv", ["manage.py", command])
    _guard()
