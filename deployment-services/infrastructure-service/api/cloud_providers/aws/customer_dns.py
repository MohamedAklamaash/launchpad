"""DNS records for a custom domain, written into the customer's own Route53 hosted zone.

Everything goes through the customer's assumed role, into a zone in the customer's own account,
and only for names at or under the claimed hostname (its ownership TXT, its ACM validation
CNAME and its alias to CloudFront). The policy limits record writes to CNAME/TXT/A/AAAA.
Without a public zone that covers the hostname, nothing is written and the dashboard shows the
records for the customer to add.
"""
import logging

from botocore.exceptions import ClientError
from django.conf import settings

logger = logging.getLogger(__name__)

# The fixed hosted zone id every CloudFront alias target uses.
CLOUDFRONT_ALIAS_ZONE_ID = "Z2FDTNDATAQYW2"


def _fqdn(name: str) -> str:
    return name.rstrip(".").lower() + "."


def _owned(record_name: str, hostname: str) -> bool:
    name, host = record_name.rstrip(".").lower(), hostname.rstrip(".").lower()
    return name == host or name.endswith(f".{host}")


class CustomerDns:
    def __init__(self, client):
        self.client = client

    def find_zone(self, hostname: str) -> dict | None:
        host = _fqdn(hostname)
        best = None
        marker = None
        while True:
            page = self.client.list_hosted_zones(**({"Marker": marker} if marker else {}))
            for zone in page.get("HostedZones", []):
                if zone.get("Config", {}).get("PrivateZone"):
                    continue
                name = _fqdn(zone["Name"])
                if (host == name or host.endswith("." + name)) and (best is None or len(name) > len(best["name"])):
                    best = {"id": zone["Id"].split("/")[-1], "name": name}
            if not page.get("IsTruncated"):
                return best
            marker = page.get("NextMarker")

    def records_at(self, zone_id: str, name: str, types) -> list[str]:
        """The record types present at exactly `name` (among `types`)."""
        target = _fqdn(name)
        page = self.client.list_resource_record_sets(HostedZoneId=zone_id, StartRecordName=target, MaxItems="10")
        return sorted({
            rrset["Type"] for rrset in page.get("ResourceRecordSets", [])
            if _fqdn(rrset["Name"]) == target and rrset["Type"] in types
        })

    @staticmethod
    def _record_set(record: dict) -> dict:
        if record.get("alias"):
            return {
                "Name": _fqdn(record["name"]), "Type": record["type"],
                "AliasTarget": {"HostedZoneId": CLOUDFRONT_ALIAS_ZONE_ID, "DNSName": _fqdn(record["alias"]),
                                "EvaluateTargetHealth": False},
            }
        value = record["value"]
        if record["type"] == "TXT":
            value = f'"{value}"'
        return {"Name": _fqdn(record["name"]), "Type": record["type"], "TTL": record.get("ttl", 300),
                "ResourceRecords": [{"Value": value}]}

    def _change(self, zone_id, action, records, hostname):
        for record in records:
            if not _owned(record["name"], hostname):
                raise ValueError(f"refusing to write {record['name']!r}: not at or under {hostname!r}")
        if not records:
            return
        self.client.change_resource_record_sets(HostedZoneId=zone_id, ChangeBatch={
            "Comment": f"Launchpad custom domain {hostname}",
            "Changes": [{"Action": action, "ResourceRecordSet": self._record_set(r)} for r in records],
        })

    def upsert(self, zone_id: str, records: list[dict], hostname: str) -> None:
        self._change(zone_id, "UPSERT", records, hostname)

    def delete(self, zone_id: str, records: list[dict], hostname: str) -> None:
        for record in records:
            try:
                self._change(zone_id, "DELETE", [record], hostname)
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") not in ("InvalidChangeBatch", "NoSuchHostedZone"):
                    raise
                logger.info("record %s %s already gone from zone %s", record["type"], record["name"], zone_id)


class FakeCustomerRoute53:
    """Demo stand-in: public zones named by DEMO_CUSTOMER_DNS_ZONES. A TXT it writes is also
    published to the fake authoritative resolver, so a demo domain verifies end to end."""

    def __init__(self, zones):
        self.zones = {z: [] for z in zones}
        self.records: dict = {}

    def list_hosted_zones(self, **_kwargs):
        return {"HostedZones": [
            {"Id": f"/hostedzone/ZDEMO{abs(hash(name)) % 10**8:08d}", "Name": _fqdn(name), "Config": {"PrivateZone": False}}
            for name in self.zones
        ], "IsTruncated": False}

    def list_resource_record_sets(self, HostedZoneId=None, StartRecordName=None, MaxItems=None):
        return {"ResourceRecordSets": list(self.records.get(HostedZoneId, []))}

    def change_resource_record_sets(self, HostedZoneId=None, ChangeBatch=None):
        from api.services.custom_domain_dns import _shared_fake_resolver

        for change in ChangeBatch["Changes"]:
            rrset = change["ResourceRecordSet"]
            zone = self.records.setdefault(HostedZoneId, [])
            zone[:] = [r for r in zone if (r["Name"], r["Type"]) != (rrset["Name"], rrset["Type"])]
            if change["Action"] != "DELETE":
                zone.append(rrset)
            if rrset["Type"] == "TXT" and rrset["Name"].startswith("_launchpad-challenge."):
                host = rrset["Name"][len("_launchpad-challenge."):].rstrip(".")
                value = rrset["ResourceRecords"][0]["Value"].strip('"')
                if change["Action"] == "DELETE":
                    _shared_fake_resolver().clear_txt(host)
                else:
                    _shared_fake_resolver().set_txt(host, value)
        return {"ChangeInfo": {"Id": "/change/CDEMO", "Status": "INSYNC"}}


_fake = None


def customer_dns(*, credentials: dict, infra_is_mock: bool, dev_mode: bool) -> CustomerDns:
    from api.services.custom_domain_dns import MockRealMismatch

    if infra_is_mock != dev_mode:
        raise MockRealMismatch("customer DNS: mock/real mismatch between the infrastructure and MODE")
    if dev_mode:
        global _fake
        if _fake is None:
            _fake = FakeCustomerRoute53(getattr(settings, "DEMO_CUSTOMER_DNS_ZONES", ["example.com"]))
        return CustomerDns(_fake)

    import boto3
    return CustomerDns(boto3.client(
        "route53",
        aws_access_key_id=credentials.get("aws_access_key_id"),
        aws_secret_access_key=credentials.get("aws_secret_access_key"),
        aws_session_token=credentials.get("aws_session_token"),
    ))
