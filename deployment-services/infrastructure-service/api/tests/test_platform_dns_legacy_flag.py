"""The platform-owned DNS zone is a legacy path, off unless LEGACY_PLATFORM_DNS_ENABLED.

Off (the default outside this suite's settings), a host runs with no dns-writer and no
platform DNS credentials: nothing publishes to it, nothing waits on it, and a leftover
ledger row never blocks a delete.
"""
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.models.platform_dns_record import PlatformDnsRecord
from django.test import override_settings

legacy_off = override_settings(LEGACY_PLATFORM_DNS_ENABLED=False)


@pytest.fixture
def infra(db):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u", role="super_admin"
    )
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4()}", cloud_provider="aws",
        max_cpu=1.0, max_memory=2.0, code="123456789012",
        is_cloud_authenticated=True, metadata={"aws_region": "us-east-1"},
    )
    infra.mint_dns_label()
    return infra


def _ledger_row(infra):
    return PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="internal-abc.us-east-1.elb.amazonaws.com", ttl=60,
    )


@pytest.mark.parametrize("compute", ["ecs_fargate", "eks"])
def test_aws_uses_the_platform_zone_only_when_the_legacy_flag_is_on(compute):
    from api.cloud_providers.registry import adapter_for

    with override_settings(LEGACY_PLATFORM_DNS_ENABLED=True):
        assert adapter_for("aws").uses_platform_edge_for(compute)
    with legacy_off:
        assert not adapter_for("aws").uses_platform_edge_for(compute)


@legacy_off
def test_reconcile_request_publishes_nothing():
    from api.services.platform_dns import producer

    with patch.object(producer, "_get_producer") as get_producer:
        producer.request_dns_reconcile(str(uuid.uuid4()), coalesce=False)
    get_producer.assert_not_called()


@legacy_off
def test_teardown_returns_at_once_and_ledger_blocks_nothing(infra):
    from api.services.platform_dns.teardown import (
        has_live_dns_state,
        request_and_await_dns_teardown,
    )

    _ledger_row(infra)
    with patch("api.services.platform_dns.teardown.request_dns_reconcile") as reconcile:
        request_and_await_dns_teardown(infra.id, timeout_seconds=0)
    reconcile.assert_not_called()
    infra.refresh_from_db()
    assert infra.dns_teardown_requested_at is None
    assert has_live_dns_state(infra.id) is False


def test_ledger_still_blocks_delete_when_the_flag_is_on(infra):
    from api.services.platform_dns.teardown import has_live_dns_state

    _ledger_row(infra)
    assert has_live_dns_state(infra.id) is True


@legacy_off
def test_custom_domain_has_no_platform_edge_target(infra):
    from api.views.custom_domain import _edge_target

    assert _edge_target(infra) is None


@override_settings(RESERVED_DOMAIN_SUFFIX=None, PLATFORM_ROOT_DOMAIN=None)
def test_no_reserved_suffix_without_a_platform_zone():
    from api.models.custom_domain import reject_reserved_suffix

    reject_reserved_suffix("app.example.com")


@legacy_off
def test_dns_writer_refuses_to_start(monkeypatch):
    from django.core.management import call_command
    from django.core.management.base import CommandError

    monkeypatch.setattr(
        "api.common.envs.application.app_config", MagicMock(is_dns_writer=True, mode="prod"),
    )
    with pytest.raises(CommandError, match="LEGACY_PLATFORM_DNS_ENABLED"):
        call_command("run_dns_writer")
