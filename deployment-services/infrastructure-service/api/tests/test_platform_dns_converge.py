import uuid

import pytest
from api.models.platform_dns_record import PlatformDnsRecord
from botocore.stub import Stubber


@pytest.fixture
def make_infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(*, alb_dns=None):
        user = User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u", role="super_admin"
        )
        infra = Infrastructure.objects.create(
            user=user, name=f"i-{uuid.uuid4()}", cloud_provider="aws",
            code="123456789012",
            metadata={"aws_region": "us-east-1"},
        )
        infra.mint_dns_label()
        if alb_dns:
            Environment.objects.create(infrastructure=infra, alb_dns=alb_dns, status="ACTIVE")
        return infra

    return _make


def _real_route53_client():
    import boto3
    return boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )


@pytest.fixture
def stubbed_client(monkeypatch):
    client = _real_route53_client()
    stubber = Stubber(client)

    def _get_route53_client(*, infra_is_mock, dev_mode):
        return client, "ZONEID123"

    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client", _get_route53_client,
    )
    stubber.activate()
    yield client, stubber
    stubber.deactivate()


def test_noop_reconcile_calls_route53_zero_times(make_infra, stubbed_client):
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra()
    _client, stubber = stubbed_client
    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)
    stubber.assert_no_pending_responses()


def test_upsert_writes_ledger_before_route53_call(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra(alb_dns="internal-abc.us-east-1.elb.amazonaws.com")
    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    stubber = Stubber(client)
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )
    edge_name = f"edge.{infra.dns_label}.launchpad.app"
    wildcard_name = f"*.{infra.dns_label}.launchpad.app"
    expected_batch = {
        "HostedZoneId": "ZONEID123",
        "ChangeBatch": {
            "Changes": [
                {
                    "Action": "UPSERT",
                    "ResourceRecordSet": {
                        "Name": f"{edge_name}.",
                        "Type": "CNAME",
                        "TTL": 60,
                        "ResourceRecords": [{"Value": "internal-abc.us-east-1.elb.amazonaws.com"}],
                    },
                },
                {
                    "Action": "UPSERT",
                    "ResourceRecordSet": {
                        "Name": r"\052." + f"{infra.dns_label}.launchpad.app.",
                        "Type": "CNAME",
                        "TTL": 300,
                        "ResourceRecords": [{"Value": edge_name}],
                    },
                },
            ],
        },
    }
    stubber.add_response(
        "change_resource_record_sets",
        {"ChangeInfo": {"Id": "/change/1", "Status": "PENDING", "SubmittedAt": "2024-01-01T00:00:00Z"}},
        expected_batch,
    )
    stubber.activate()

    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    stubber.assert_no_pending_responses()
    ledger = PlatformDnsRecord.objects.filter(infrastructure_id=infra.id)
    assert {row.record_name for row in ledger} == {edge_name, wildcard_name}
    assert all(row.synced_at is None for row in ledger)
    assert all(row.change_id == "/change/1" for row in ledger)
    stubber.deactivate()


def test_upsert_stamps_synced_at_immediately_when_change_batch_is_already_insync(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra(alb_dns="internal-abc.us-east-1.elb.amazonaws.com")
    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    stubber = Stubber(client)
    stubber.add_response(
        "change_resource_record_sets",
        {"ChangeInfo": {"Id": "/change/1", "Status": "INSYNC", "SubmittedAt": "2024-01-01T00:00:00Z"}},
        {
            "HostedZoneId": "ZONEID123",
            "ChangeBatch": {
                "Changes": [
                    {
                        "Action": "UPSERT",
                        "ResourceRecordSet": {
                            "Name": f"edge.{infra.dns_label}.launchpad.app.",
                            "Type": "CNAME", "TTL": 60,
                            "ResourceRecords": [{"Value": "internal-abc.us-east-1.elb.amazonaws.com"}],
                        },
                    },
                    {
                        "Action": "UPSERT",
                        "ResourceRecordSet": {
                            "Name": r"\052." + f"{infra.dns_label}.launchpad.app.",
                            "Type": "CNAME", "TTL": 300,
                            "ResourceRecords": [{"Value": f"edge.{infra.dns_label}.launchpad.app"}],
                        },
                    },
                ],
            },
        },
    )
    stubber.activate()
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )

    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    stubber.assert_no_pending_responses()
    ledger = PlatformDnsRecord.objects.filter(infrastructure_id=infra.id)
    assert all(row.synced_at is not None and row.change_id is None for row in ledger)
    stubber.deactivate()


def test_pending_change_is_caught_up_on_a_later_reconcile(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra(alb_dns="internal-abc.us-east-1.elb.amazonaws.com")
    edge_name = f"edge.{infra.dns_label}.launchpad.app"
    wildcard_name = f"*.{infra.dns_label}.launchpad.app"
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge", record_name=edge_name, record_type="CNAME",
        record_value="internal-abc.us-east-1.elb.amazonaws.com", ttl=60, change_id="/change/pending",
    )
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="wildcard", record_name=wildcard_name, record_type="CNAME",
        record_value=edge_name, ttl=300, change_id="/change/pending",
    )

    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    stubber = Stubber(client)
    stubber.add_response(
        "get_change",
        {"ChangeInfo": {"Id": "/change/pending", "Status": "INSYNC", "SubmittedAt": "2024-01-01T00:00:00Z"}},
        {"Id": "/change/pending"},
    )
    stubber.add_response(
        "get_change",
        {"ChangeInfo": {"Id": "/change/pending", "Status": "INSYNC", "SubmittedAt": "2024-01-01T00:00:00Z"}},
        {"Id": "/change/pending"},
    )
    stubber.activate()
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )

    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    stubber.assert_no_pending_responses()
    ledger = PlatformDnsRecord.objects.filter(infrastructure_id=infra.id)
    assert all(row.synced_at is not None and row.change_id is None for row in ledger)
    stubber.deactivate()


def test_converge_never_calls_get_change_inline_regardless_of_change_batch_size(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra(alb_dns="internal-abc.us-east-1.elb.amazonaws.com")
    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    stubber = Stubber(client)
    stubber.add_response(
        "change_resource_record_sets",
        {"ChangeInfo": {"Id": "/change/slow", "Status": "PENDING", "SubmittedAt": "2024-01-01T00:00:00Z"}},
        {
            "HostedZoneId": "ZONEID123",
            "ChangeBatch": {
                "Changes": [
                    {
                        "Action": "UPSERT",
                        "ResourceRecordSet": {
                            "Name": f"edge.{infra.dns_label}.launchpad.app.",
                            "Type": "CNAME", "TTL": 60,
                            "ResourceRecords": [{"Value": "internal-abc.us-east-1.elb.amazonaws.com"}],
                        },
                    },
                    {
                        "Action": "UPSERT",
                        "ResourceRecordSet": {
                            "Name": r"\052." + f"{infra.dns_label}.launchpad.app.",
                            "Type": "CNAME", "TTL": 300,
                            "ResourceRecords": [{"Value": f"edge.{infra.dns_label}.launchpad.app"}],
                        },
                    },
                ],
            },
        },
    )
    stubber.activate()
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )

    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    stubber.assert_no_pending_responses()
    ledger = PlatformDnsRecord.objects.filter(infrastructure_id=infra.id)
    assert all(row.synced_at is None for row in ledger)
    assert all(row.change_id == "/change/slow" for row in ledger)
    stubber.deactivate()


def test_sweep_confirms_pending_rows_sharing_one_change_id_with_a_single_get_change_call(make_infra):
    from api.services.platform_dns.converge import sweep_pending_dns_syncs

    infra = make_infra()
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="x.us-east-1.elb.amazonaws.com", ttl=60, change_id="/change/shared",
    )
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="wildcard",
        record_name=f"*.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value=f"edge.{infra.dns_label}.launchpad.app", ttl=300, change_id="/change/shared",
    )

    client = type("C", (), {"calls": 0})()

    def _get_change(Id=None):
        client.calls += 1
        return {"ChangeInfo": {"Id": Id, "Status": "INSYNC"}}

    client.get_change = _get_change

    confirmed = sweep_pending_dns_syncs(client)

    assert confirmed == 2
    assert client.calls == 1
    ledger = PlatformDnsRecord.objects.filter(infrastructure_id=infra.id)
    assert all(row.synced_at is not None and row.change_id is None for row in ledger)


def test_sweep_leaves_still_pending_rows_untouched_and_never_raises(make_infra):
    from api.services.platform_dns.converge import sweep_pending_dns_syncs

    infra = make_infra()
    row = PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="x.us-east-1.elb.amazonaws.com", ttl=60, change_id="/change/slow",
    )

    client = type("C", (), {
        "get_change": staticmethod(lambda Id=None: {"ChangeInfo": {"Id": Id, "Status": "PENDING"}}),
    })()

    confirmed = sweep_pending_dns_syncs(client)

    assert confirmed == 0
    row.refresh_from_db()
    assert row.synced_at is None
    assert row.change_id == "/change/slow"


def test_sweep_swallows_get_change_errors_per_change_id(make_infra):
    from api.services.platform_dns.converge import sweep_pending_dns_syncs

    infra = make_infra()
    row = PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="x.us-east-1.elb.amazonaws.com", ttl=60, change_id="/change/broken",
    )

    def _boom(Id=None):
        raise RuntimeError("Route53 unavailable")

    client = type("C", (), {"get_change": staticmethod(_boom)})()

    confirmed = sweep_pending_dns_syncs(client)

    assert confirmed == 0
    row.refresh_from_db()
    assert row.synced_at is None


def test_sweep_ignores_rows_with_no_change_id(make_infra):
    from api.services.platform_dns.converge import sweep_pending_dns_syncs

    infra = make_infra()
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="x.us-east-1.elb.amazonaws.com", ttl=60,
    )

    client = type("C", (), {"get_change": staticmethod(lambda Id=None: (_ for _ in ()).throw(
        AssertionError("get_change should never be called")
    ))})()

    confirmed = sweep_pending_dns_syncs(client)

    assert confirmed == 0


def test_orphaned_ledger_row_is_deleted_when_no_longer_desired(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra()
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="stale-alb.us-east-1.elb.amazonaws.com", ttl=60,
    )

    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    live_record = {
        "Name": f"edge.{infra.dns_label}.launchpad.app.",
        "Type": "CNAME",
        "TTL": 60,
        "ResourceRecords": [{"Value": "stale-alb.us-east-1.elb.amazonaws.com"}],
    }
    stubber = Stubber(client)
    stubber.add_response(
        "list_resource_record_sets",
        {"ResourceRecordSets": [live_record], "IsTruncated": False, "MaxItems": "1"},
        {
            "HostedZoneId": "ZONEID123",
            "StartRecordName": f"edge.{infra.dns_label}.launchpad.app.",
            "StartRecordType": "CNAME",
            "MaxItems": "1",
        },
    )
    stubber.add_response(
        "change_resource_record_sets",
        {"ChangeInfo": {"Id": "/change/1", "Status": "PENDING", "SubmittedAt": "2024-01-01T00:00:00Z"}},
        {
            "HostedZoneId": "ZONEID123",
            "ChangeBatch": {"Changes": [{"Action": "DELETE", "ResourceRecordSet": live_record}]},
        },
    )
    stubber.activate()
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )

    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    stubber.assert_no_pending_responses()
    assert not PlatformDnsRecord.objects.filter(infrastructure_id=infra.id).exists()
    stubber.deactivate()


def test_delete_drops_stale_ledger_row_without_calling_route53_when_record_already_gone(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns

    infra = make_infra()
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="stale-alb.us-east-1.elb.amazonaws.com", ttl=60,
    )

    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    stubber = Stubber(client)
    stubber.add_response(
        "list_resource_record_sets",
        {"ResourceRecordSets": [], "IsTruncated": False, "MaxItems": "1"},
        {
            "HostedZoneId": "ZONEID123",
            "StartRecordName": f"edge.{infra.dns_label}.launchpad.app.",
            "StartRecordType": "CNAME",
            "MaxItems": "1",
        },
    )
    stubber.activate()
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )

    converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    stubber.assert_no_pending_responses()
    assert not PlatformDnsRecord.objects.filter(infrastructure_id=infra.id).exists()
    stubber.deactivate()


def test_ledger_row_not_removed_if_route53_call_fails(make_infra, monkeypatch):
    import boto3
    from api.services.platform_dns.converge import converge_platform_dns
    from botocore.exceptions import ClientError

    infra = make_infra()
    PlatformDnsRecord.objects.create(
        infrastructure_id=infra.id, kind="edge",
        record_name=f"edge.{infra.dns_label}.launchpad.app", record_type="CNAME",
        record_value="stale-alb.us-east-1.elb.amazonaws.com", ttl=60,
    )

    client = boto3.client(
        "route53", region_name="us-east-1",
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake",
    )
    stubber = Stubber(client)
    stubber.add_response(
        "list_resource_record_sets",
        {
            "ResourceRecordSets": [{
                "Name": f"edge.{infra.dns_label}.launchpad.app.",
                "Type": "CNAME", "TTL": 60,
                "ResourceRecords": [{"Value": "stale-alb.us-east-1.elb.amazonaws.com"}],
            }],
            "IsTruncated": False,
            "MaxItems": "1",
        },
        {
            "HostedZoneId": "ZONEID123",
            "StartRecordName": f"edge.{infra.dns_label}.launchpad.app.",
            "StartRecordType": "CNAME",
            "MaxItems": "1",
        },
    )
    stubber.add_client_error("change_resource_record_sets", service_error_code="Throttling")
    stubber.activate()
    monkeypatch.setattr(
        "api.services.platform_dns.converge.get_route53_client",
        lambda *, infra_is_mock, dev_mode: (client, "ZONEID123"),
    )

    with pytest.raises(ClientError):
        converge_platform_dns(str(infra.id), infra_is_mock=False, dev_mode=False)

    assert PlatformDnsRecord.objects.filter(infrastructure_id=infra.id).exists()
    stubber.deactivate()


def test_advisory_lock_is_noop_on_sqlite(make_infra):
    from api.services.platform_dns.converge import _acquire_infra_lock
    from django.db import connection

    assert connection.vendor != "postgresql"
    _acquire_infra_lock("00000000-0000-0000-0000-000000000000")


def test_advisory_lock_issues_pg_advisory_xact_lock_on_postgres(monkeypatch):
    from unittest.mock import MagicMock

    from api.services.platform_dns.converge import _acquire_infra_lock

    fake_cursor = MagicMock()
    fake_cursor.__enter__ = MagicMock(return_value=fake_cursor)
    fake_cursor.__exit__ = MagicMock(return_value=False)
    fake_connection = MagicMock(vendor="postgresql")
    fake_connection.cursor.return_value = fake_cursor

    monkeypatch.setattr("api.services.platform_dns.converge.connection", fake_connection)

    _acquire_infra_lock("infra-123")

    fake_cursor.execute.assert_called_once_with(
        "SELECT pg_advisory_xact_lock(hashtext(%s))", ["infra-123"],
    )
