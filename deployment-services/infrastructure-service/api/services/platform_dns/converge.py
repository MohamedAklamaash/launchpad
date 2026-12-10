import logging

from api.models.platform_dns_record import PlatformDnsRecord
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from . import naming
from .desired_state import DesiredRecord, compute_desired_state
from .route53_client import get_route53_client

logger = logging.getLogger(__name__)

_KIND_DELETE_ORDER = {"wildcard": 0, "edge": 1, "validation": 2}


def _acquire_infra_lock(infrastructure_id: str) -> None:
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [str(infrastructure_id)])


def converge_platform_dns(infrastructure_id: str, *, infra_is_mock: bool, dev_mode: bool) -> None:
    route53_error = None
    client = None
    zone_id = None
    to_upsert: list[DesiredRecord] = []
    to_delete: list = []

    def _client():
        nonlocal client, zone_id
        if client is None:
            client, zone_id = get_route53_client(infra_is_mock=infra_is_mock, dev_mode=dev_mode)
        return client, zone_id

    with transaction.atomic():
        _acquire_infra_lock(infrastructure_id)

        base_domain = settings.PLATFORM_BASE_DOMAIN
        desired = compute_desired_state(infrastructure_id)
        for record in desired:
            naming.assert_two_labels_below_apex(record.name, base_domain)
        desired_by_key = {(record.name, record.record_type): record for record in desired}

        ledger_by_key = {
            (row.record_name, row.record_type): row
            for row in PlatformDnsRecord.objects.filter(infrastructure_id=infrastructure_id)
        }

        pending_sync_rows = [row for row in ledger_by_key.values() if row.synced_at is None and row.change_id]
        if pending_sync_rows:
            _stamp_pending_syncs(_client()[0], pending_sync_rows)

        to_upsert = [
            record for key, record in desired_by_key.items()
            if key not in ledger_by_key
            or ledger_by_key[key].record_value != record.value
            or ledger_by_key[key].ttl != record.ttl
        ]
        to_delete = sorted(
            (row for key, row in ledger_by_key.items() if key not in desired_by_key),
            key=lambda row: _KIND_DELETE_ORDER.get(row.kind, 99),
        )

        if not to_upsert and not to_delete:
            return

        client, zone_id = _client()

        delete_pairs = []
        stale_ledger_ids = []
        for row in to_delete:
            live_record = _fetch_live_record(client, zone_id, row.record_name, row.record_type)
            if live_record is None:
                stale_ledger_ids.append(row.id)
            else:
                delete_pairs.append((row, live_record))

        if stale_ledger_ids:
            PlatformDnsRecord.objects.filter(id__in=stale_ledger_ids).delete()

        for record in to_upsert:
            PlatformDnsRecord.objects.update_or_create(
                infrastructure_id=infrastructure_id,
                record_name=record.name,
                record_type=record.record_type,
                defaults={
                    "kind": record.kind, "record_value": record.value, "ttl": record.ttl,
                    "synced_at": None, "change_id": None,
                },
            )

        changes = [_upsert_change(record) for record in to_upsert] + [
            _delete_change(live_record) for _row, live_record in delete_pairs
        ]
        change_id = None
        change_status = None
        if changes:
            try:
                response = client.change_resource_record_sets(HostedZoneId=zone_id, ChangeBatch={"Changes": changes})
                change_info = response.get("ChangeInfo", {})
                change_id = change_info.get("Id")
                change_status = change_info.get("Status")
            except Exception as exc:
                route53_error = exc

        if route53_error is None:
            if delete_pairs:
                PlatformDnsRecord.objects.filter(id__in=[row.id for row, _live in delete_pairs]).delete()
            if to_upsert and change_id:
                pair_condition = Q()
                for record in to_upsert:
                    pair_condition |= Q(record_name=record.name, record_type=record.record_type)
                q = PlatformDnsRecord.objects.filter(pair_condition, infrastructure_id=infrastructure_id)
                if change_status == "INSYNC":
                    q.update(synced_at=timezone.now(), change_id=None)
                else:
                    q.update(change_id=change_id)

    if route53_error is not None:
        raise route53_error

    for record in to_upsert:
        logger.info(
            "platform DNS upserted %s record for infra %s: %s -> %s",
            record.kind, infrastructure_id, record.name, record.value,
        )
    for row in to_delete:
        logger.info(
            "platform DNS deleted %s record for infra %s: %s",
            row.kind, infrastructure_id, row.record_name,
        )


def _stamp_pending_syncs(client, rows: list) -> None:
    for row in rows:
        try:
            status = client.get_change(Id=row.change_id)["ChangeInfo"]["Status"]
        except Exception:
            logger.warning("platform DNS GetChange catch-up failed for %s (will retry next reconcile)",
                            row.change_id, exc_info=True)
            continue
        if status == "INSYNC":
            PlatformDnsRecord.objects.filter(id=row.id, change_id=row.change_id).update(
                synced_at=timezone.now(), change_id=None,
            )


def sweep_pending_dns_syncs(client) -> int:
    pending = list(
        PlatformDnsRecord.objects.filter(synced_at__isnull=True).exclude(change_id__isnull=True).exclude(change_id="")
    )
    rows_by_change_id: dict[str, list] = {}
    for row in pending:
        rows_by_change_id.setdefault(row.change_id, []).append(row)

    confirmed = 0
    for change_id, rows in rows_by_change_id.items():
        try:
            status = client.get_change(Id=change_id)["ChangeInfo"]["Status"]
        except Exception:
            logger.warning(
                "sync_platform_dns_changes: GetChange failed for %s (will retry next run)",
                change_id, exc_info=True,
            )
            continue
        if status != "INSYNC":
            continue
        updated = PlatformDnsRecord.objects.filter(
            id__in=[row.id for row in rows], change_id=change_id,
        ).update(synced_at=timezone.now(), change_id=None)
        confirmed += updated
    return confirmed


def _fetch_live_record(client, zone_id: str, name: str, record_type: str) -> dict | None:
    wire_name = naming.denormalize_for_route53(name)
    response = client.list_resource_record_sets(
        HostedZoneId=zone_id, StartRecordName=wire_name, StartRecordType=record_type, MaxItems="1",
    )
    record_sets = response.get("ResourceRecordSets", [])
    if not record_sets:
        return None
    candidate = record_sets[0]
    if candidate["Name"] != wire_name or candidate["Type"] != record_type:
        return None
    return candidate


def _upsert_change(record: DesiredRecord) -> dict:
    return {
        "Action": "UPSERT",
        "ResourceRecordSet": {
            "Name": naming.denormalize_for_route53(record.name),
            "Type": record.record_type,
            "TTL": record.ttl,
            "ResourceRecords": [{"Value": record.value}],
        },
    }


def _delete_change(live_record: dict) -> dict:
    return {"Action": "DELETE", "ResourceRecordSet": live_record}
