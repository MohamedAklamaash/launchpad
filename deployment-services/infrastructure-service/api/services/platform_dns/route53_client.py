import logging
import os
from dataclasses import dataclass

from . import naming

logger = logging.getLogger(__name__)

DNS_WRITER_IAM_ARN_SUFFIX = "user/launchpad-platform-dns-writer"


class PlatformDnsMisconfigured(RuntimeError):
    pass


class MockRealMismatch(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PlatformDnsZoneConfig:
    base_domain: str
    zone_id: str
    account_id: str
    access_key_id: str
    secret_access_key: str
    region: str = "us-east-1"


def load_platform_dns_config() -> PlatformDnsZoneConfig | None:
    base_domain = os.environ.get("PLATFORM_BASE_DOMAIN", "").strip().lower().rstrip(".")
    zone_id = os.environ.get("PLATFORM_DNS_ZONE_ID", "")
    account_id = os.environ.get("PLATFORM_DNS_ACCOUNT_ID", "")
    access_key_id = os.environ.get("PLATFORM_DNS_ACCESS_KEY_ID", "")
    secret_access_key = os.environ.get("PLATFORM_DNS_SECRET_ACCESS_KEY", "")
    if not all([base_domain, zone_id, account_id, access_key_id, secret_access_key]):
        return None
    return PlatformDnsZoneConfig(
        base_domain=base_domain,
        zone_id=zone_id,
        account_id=account_id,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
    )


def build_real_route53_client(config: PlatformDnsZoneConfig):
    import boto3

    return boto3.client(
        "route53",
        region_name=config.region,
        aws_access_key_id=config.access_key_id,
        aws_secret_access_key=config.secret_access_key,
    )


def assert_caller_identity(config: PlatformDnsZoneConfig) -> None:
    import boto3

    sts = boto3.client(
        "sts",
        region_name=config.region,
        aws_access_key_id=config.access_key_id,
        aws_secret_access_key=config.secret_access_key,
    )
    identity = sts.get_caller_identity()
    account = identity.get("Account")
    arn = identity.get("Arn", "")
    if account != config.account_id:
        raise PlatformDnsMisconfigured(
            f"platform DNS credential resolved to account {account!r}, expected "
            f"{config.account_id!r}"
        )
    expected_arn = f"arn:aws:iam::{config.account_id}:{DNS_WRITER_IAM_ARN_SUFFIX}"
    if arn != expected_arn:
        raise PlatformDnsMisconfigured(
            f"platform DNS credential ARN {arn!r} is not the dedicated writer user "
            f"({expected_arn!r})"
        )
    logger.info("platform DNS writer identity verified: %s", arn)


def assert_zone_matches_base_domain(client, config: PlatformDnsZoneConfig) -> None:
    response = client.get_hosted_zone(Id=config.zone_id)
    zone_name = response["HostedZone"]["Name"].rstrip(".").lower()
    if zone_name != config.base_domain:
        raise PlatformDnsMisconfigured(
            f"PLATFORM_DNS_ZONE_ID {config.zone_id!r} is the hosted zone for "
            f"{zone_name!r}, not PLATFORM_BASE_DOMAIN {config.base_domain!r}"
        )


class FakeRoute53Zone:
    def __init__(self, zone_id: str = "MOCKZONEID"):
        self.zone_id = zone_id
        self._records: dict[tuple[str, str], dict] = {}

    def get_hosted_zone(self, Id=None):
        return {"HostedZone": {"Id": Id or self.zone_id, "Name": "mock.invalid."}}

    def list_resource_record_sets(
        self, HostedZoneId=None, StartRecordName=None, StartRecordType=None, MaxItems=None,
    ):
        all_sets = [
            {
                "Name": name,
                "Type": rtype,
                "TTL": rec["ttl"],
                "ResourceRecords": [{"Value": rec["value"]}],
            }
            for (name, rtype), rec in sorted(self._records.items())
        ]
        start_index = 0
        if StartRecordName is not None:
            start_key = (StartRecordName, StartRecordType or "")
            for i, rrs in enumerate(all_sets):
                if (rrs["Name"], rrs["Type"]) >= start_key:
                    start_index = i
                    break
            else:
                start_index = len(all_sets)

        max_items = int(MaxItems) if MaxItems is not None else len(all_sets) or 1
        page = all_sets[start_index:start_index + max_items]
        truncated = start_index + max_items < len(all_sets)
        response = {"ResourceRecordSets": page, "IsTruncated": truncated}
        if truncated:
            next_rrs = all_sets[start_index + max_items]
            response["NextRecordName"] = next_rrs["Name"]
            response["NextRecordType"] = next_rrs["Type"]
        return response

    def change_resource_record_sets(self, HostedZoneId=None, ChangeBatch=None):
        for change in ChangeBatch["Changes"]:
            rrs = change["ResourceRecordSet"]
            key = (rrs["Name"], rrs["Type"])
            if change["Action"] in ("UPSERT", "CREATE"):
                self._records[key] = {
                    "ttl": rrs["TTL"],
                    "value": rrs["ResourceRecords"][0]["Value"],
                }
            elif change["Action"] == "DELETE":
                self._records.pop(key, None)
        return {"ChangeInfo": {"Id": "/change/MOCK", "Status": "INSYNC"}}

    def get_change(self, Id=None):
        return {"ChangeInfo": {"Id": Id or "/change/MOCK", "Status": "INSYNC"}}


_fake_zone_singleton: FakeRoute53Zone | None = None


def _shared_fake_zone() -> FakeRoute53Zone:
    global _fake_zone_singleton
    if _fake_zone_singleton is None:
        _fake_zone_singleton = FakeRoute53Zone()
    return _fake_zone_singleton


def reset_fake_zone_for_tests() -> None:
    global _fake_zone_singleton
    _fake_zone_singleton = None


def get_route53_client(*, infra_is_mock: bool, dev_mode: bool):
    if infra_is_mock and not dev_mode:
        raise MockRealMismatch("refusing platform DNS write for a mock infrastructure outside dev mode")
    if dev_mode and not infra_is_mock:
        raise MockRealMismatch("refusing real platform DNS write for a mock infrastructure check inside dev mode")

    if dev_mode:
        return _shared_fake_zone(), _shared_fake_zone().zone_id

    config = load_platform_dns_config()
    if config is None:
        raise PlatformDnsMisconfigured(
            "platform DNS zone is not configured (PLATFORM_DNS_ZONE_ID/ACCOUNT_ID/"
            "ACCESS_KEY_ID/SECRET_ACCESS_KEY) — refusing to write in production"
        )
    return build_real_route53_client(config), config.zone_id


__all__ = [
    "DNS_WRITER_IAM_ARN_SUFFIX",
    "FakeRoute53Zone",
    "MockRealMismatch",
    "PlatformDnsMisconfigured",
    "PlatformDnsZoneConfig",
    "assert_caller_identity",
    "build_real_route53_client",
    "get_route53_client",
    "load_platform_dns_config",
    "naming",
    "reset_fake_zone_for_tests",
]
