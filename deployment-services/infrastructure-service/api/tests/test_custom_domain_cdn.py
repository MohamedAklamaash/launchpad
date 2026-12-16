"""Custom domains on an infrastructure with its CloudFront URL (cdn mode), with the legacy
platform zone off: the certificate is requested in us-east-1, the ownership TXT and ACM
validation CNAME go into the customer's own Route53 zone when one covers the hostname (or are
shown to add), verification asks application-service for the domain's distribution and
aliases the hostname to it, and every teardown path removes exactly what was written."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.cloud_providers.aws import customer_dns
from api.services import cert_bootstrap, custom_domain_cert, custom_domain_dns
from api.services.custom_domain_service import NO_ROUTING_MESSAGE, CustomDomainService
from django.test import override_settings

TARGET = "d111111abcdef8.cloudfront.net"


@pytest.fixture(autouse=True)
def _fakes(settings):
    settings.LEGACY_PLATFORM_DNS_ENABLED = False
    settings.DEMO_CUSTOMER_DNS_ZONES = ["example.com", "sub.example.com"]
    cert_bootstrap.reset_fake_acm_for_tests()
    custom_domain_dns.reset_fake_resolver_for_tests()
    customer_dns._fake = None
    with patch("api.services.custom_domain_service.is_dev_mode", return_value=True), \
         patch("api.services.custom_domain_service.assume_role_credentials_only", return_value={}):
        yield
    customer_dns._fake = None


@pytest.fixture
def infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="t", role="super_admin")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1024, max_memory=512,
        code="123456789012", is_mock=True, compute_type="ecs_fargate", region="eu-west-1",
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE", alb_dns="lp-x.eu-west-1.elb.amazonaws.com",
                               app_domain="dabc.cloudfront.net")
    return infra


def _claim(infra, hostname="app.sub.example.com"):
    ok = SimpleNamespace(status_code=200, json=lambda: {"infrastructure_id": str(infra.id)}, text="")
    with patch("shared.resilience.http_client.ResilientHttpClient.get", return_value=ok):
        return CustomDomainService().claim_domain(infra.user_id, infra.id, uuid.uuid4(), hostname)


def _zone_changes():
    return customer_dns._fake


def test_claim_is_refused_without_a_cdn_or_the_legacy_zone(infra):
    infra.environments.update(app_domain=None)
    with pytest.raises(ValueError, match="Refresh policy"):
        _claim(infra)
    assert "Refresh policy" in NO_ROUTING_MESSAGE


def test_claim_requests_the_certificate_in_us_east_1_and_writes_into_the_customer_zone(infra):
    with patch.object(custom_domain_cert, "request_certificate", wraps=custom_domain_cert.request_certificate) as req:
        domain, token, validation = _claim(infra)

    assert req.call_args.kwargs["region"] == "us-east-1"
    domain.refresh_from_db()
    assert domain.routing_mode == "cdn"
    zone = customer_dns.CustomerDns(customer_dns._fake).find_zone("app.sub.example.com")
    assert domain.dns_zone_id == zone["id"]
    assert {"name": "_launchpad-challenge.app.sub.example.com", "type": "TXT", "value": token} in domain.dns_records
    if validation:
        assert validation in domain.dns_records
    assert custom_domain_dns.verify_ownership_token(domain, infra_is_mock=True, dev_mode=True)


def test_without_a_matching_zone_nothing_is_written(infra):
    domain, _token, _validation = _claim(infra, hostname="app.other.org")
    domain.refresh_from_db()
    assert domain.dns_zone_id is None and domain.dns_records == []


def test_verify_attaches_in_cdn_mode_and_aliases_the_hostname(infra):
    domain, _token, _validation = _claim(infra)
    with patch.object(CustomDomainService, "_attach", return_value={"routing_target": TARGET}) as attach, \
            patch.object(custom_domain_cert, "certificate_status", return_value="ISSUED") as status:
        verified = CustomDomainService().verify_domain(infra.user_id, infra.id, domain.id)

    assert attach.call_args.kwargs["mode"] == "cdn"
    assert status.call_args.kwargs["region"] == custom_domain_cert_region(domain)
    assert verified.status == "VALIDATED" and verified.routing_target == TARGET
    verified.refresh_from_db()
    assert {"name": "app.sub.example.com", "type": "A", "alias": TARGET} in verified.dns_records
    assert {"name": "app.sub.example.com", "type": "AAAA", "alias": TARGET} in verified.dns_records


def custom_domain_cert_region(domain):
    domain.refresh_from_db()
    parts = domain.cert_arn.split(":")
    return parts[3] if parts[2] == "acm" else "us-east-1"


def test_teardown_removes_what_was_written_before_deleting_the_certificate(infra):
    domain, _token, _validation = _claim(infra)
    order = []
    real_delete = customer_dns.CustomerDns.delete

    def spy_delete(self, zone_id, records, hostname):
        order.append(("dns", len(records)))
        return real_delete(self, zone_id, records, hostname)

    with patch.object(CustomDomainService, "_detach", return_value=True), \
            patch.object(customer_dns.CustomerDns, "delete", spy_delete), \
            patch.object(custom_domain_cert, "delete_certificate",
                         side_effect=lambda *a, **k: order.append(("cert", k["region"])) or True):
        CustomDomainService().delete_domain(infra.user_id, infra.id, domain.id)

    domain.refresh_from_db()
    assert order[0][0] == "dns" and order[0][1] >= 1
    assert order[1][0] == "cert"
    assert domain.dns_records == [] and domain.status == "DISABLED"
    assert not custom_domain_dns.verify_ownership_token(domain, infra_is_mock=True, dev_mode=True)


def test_a_failed_record_removal_leaves_the_domain_disabling(infra):
    domain, _token, _validation = _claim(infra)
    with patch.object(CustomDomainService, "_detach", return_value=True), \
            patch.object(customer_dns.CustomerDns, "delete", side_effect=RuntimeError("throttled")), \
            patch.object(custom_domain_cert, "delete_certificate") as delete_cert:
        CustomDomainService().delete_domain(infra.user_id, infra.id, domain.id)
    domain.refresh_from_db()
    assert domain.status == "DISABLING" and domain.dns_records
    delete_cert.assert_not_called()


@override_settings(LEGACY_PLATFORM_DNS_ENABLED=True)
def test_legacy_zone_without_a_cdn_keeps_the_alb_mode(infra):
    infra.environments.update(app_domain=None)
    with patch.object(custom_domain_cert, "request_certificate", wraps=custom_domain_cert.request_certificate) as req:
        domain, _token, _validation = _claim(infra)
    domain.refresh_from_db()
    assert domain.routing_mode == "alb" and domain.dns_records == []
    assert req.call_args.kwargs["region"] != "us-east-1"


class _Zones:
    def __init__(self, zones, truncate=False):
        self.zones = zones
        self.changes = []

    def list_hosted_zones(self, **kw):
        return {"HostedZones": self.zones, "IsTruncated": False}

    def change_resource_record_sets(self, **kw):
        self.changes.append(kw)


def test_find_zone_picks_the_longest_public_suffix():
    dns = customer_dns.CustomerDns(_Zones([
        {"Id": "/hostedzone/Z1", "Name": "example.com.", "Config": {"PrivateZone": False}},
        {"Id": "/hostedzone/Z2", "Name": "sub.example.com.", "Config": {"PrivateZone": False}},
        {"Id": "/hostedzone/Z3", "Name": "app.sub.example.com.", "Config": {"PrivateZone": True}},
        {"Id": "/hostedzone/Z4", "Name": "le.com.", "Config": {"PrivateZone": False}},
    ]))
    assert dns.find_zone("app.sub.example.com") == {"id": "Z2", "name": "sub.example.com."}
    assert dns.find_zone("example.com") == {"id": "Z1", "name": "example.com."}
    assert dns.find_zone("nope.org") is None


def test_writes_stay_at_or_under_the_hostname_and_aliases_target_cloudfront():
    zones = _Zones([])
    dns = customer_dns.CustomerDns(zones)
    with pytest.raises(ValueError, match="not at or under"):
        dns.upsert("Z1", [{"name": "www.example.com", "type": "CNAME", "value": "x"}], "app.example.com")
    dns.upsert("Z1", [
        {"name": "_launchpad-challenge.app.example.com", "type": "TXT", "value": "tok"},
        {"name": "app.example.com", "type": "A", "alias": TARGET},
    ], "app.example.com")
    txt, alias = [c["ResourceRecordSet"] for c in zones.changes[0]["ChangeBatch"]["Changes"]]
    assert txt["ResourceRecords"] == [{"Value": '"tok"'}]
    assert alias["AliasTarget"] == {"HostedZoneId": "Z2FDTNDATAQYW2", "DNSName": TARGET + ".",
                                    "EvaluateTargetHealth": False}


def _second_infra_in_the_same_account(infra):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="b", role="super_admin")
    other = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1024, max_memory=512,
        code=infra.code, is_mock=True, compute_type="ecs_fargate", region="eu-west-1",
    )
    Environment.objects.create(infrastructure=other, status="ACTIVE", alb_dns="lp-y.eu-west-1.elb.amazonaws.com",
                               app_domain="dxyz.cloudfront.net")
    return other


def test_a_hostname_validated_elsewhere_cannot_be_claimed_over_its_records(infra):
    """Two infrastructures (two tenants) on one AWS account reach the same Route53 zone. A second claim
    of a live hostname would UPSERT its ownership TXT over the live one, and the live domain would
    then fail revalidation and lose its alias to the claimant."""
    from api.services.custom_domain_service import CustomDomainConflictError

    domain, _token, _validation = _claim(infra)
    with patch.object(CustomDomainService, "_attach", return_value={"routing_target": TARGET}), \
            patch.object(custom_domain_cert, "certificate_status", return_value="ISSUED"):
        CustomDomainService().verify_domain(infra.user_id, infra.id, domain.id)
    other = _second_infra_in_the_same_account(infra)

    for spelling in ("app.sub.example.com", "APP.sub.example.com."):
        with pytest.raises(CustomDomainConflictError, match="already connected"):
            _claim(other, hostname=spelling)

    domain.refresh_from_db()
    assert domain.status == "VALIDATED"
    assert custom_domain_dns.verify_ownership_token(domain, infra_is_mock=True, dev_mode=True)
    assert other.custom_domains.count() == 0


def test_a_pending_claim_does_not_block_another_claim(infra):
    _claim(infra)
    other = _second_infra_in_the_same_account(infra)
    domain, _token, _validation = _claim(other)
    assert domain.status == "PENDING"


def test_a_hostname_still_being_torn_down_cannot_be_claimed_yet(infra):
    """The live domain's teardown deletes the ACM validation CNAME, which a new claim in the same
    account shares, so the claim waits until the teardown has finished."""
    from api.services.custom_domain_service import CustomDomainConflictError

    domain, _token, _validation = _claim(infra)
    domain.status = "DISABLING"
    domain.save(update_fields=["status"])
    other = _second_infra_in_the_same_account(infra)
    with pytest.raises(CustomDomainConflictError, match="still being removed"):
        _claim(other)

    domain.status = "DISABLED"
    domain.save(update_fields=["status"])
    claimed, _token, _validation = _claim(other)
    assert claimed.status == "PENDING"


def _verify(infra, domain):
    with patch.object(CustomDomainService, "_attach", return_value={"routing_target": TARGET}), \
            patch.object(custom_domain_cert, "certificate_status", return_value="ISSUED"):
        return CustomDomainService().verify_domain(infra.user_id, infra.id, domain.id)


def test_verify_never_overwrites_a_record_the_customer_already_has(infra):
    domain, _token, _validation = _claim(infra)
    domain.refresh_from_db()
    customer_dns.CustomerDns(customer_dns._fake).upsert(
        domain.dns_zone_id, [{"name": "app.sub.example.com", "type": "A", "alias": "their-lb.example.net"}],
        "app.sub.example.com",
    )
    # That record is the customer's own, not in domain.dns_records.
    verified = _verify(infra, domain)
    verified.refresh_from_db()
    assert not any(r["type"] in ("A", "AAAA") for r in verified.dns_records)
    zone = customer_dns._fake.records[domain.dns_zone_id]
    [a] = [r for r in zone if r["Type"] == "A"]
    assert a["AliasTarget"]["DNSName"] == "their-lb.example.net."


def test_a_failed_zone_read_writes_no_alias(infra):
    domain, _token, _validation = _claim(infra)
    with patch.object(customer_dns.CustomerDns, "records_at", side_effect=RuntimeError("throttled")):
        verified = _verify(infra, domain)
    verified.refresh_from_db()
    assert not any(r["type"] in ("A", "AAAA") for r in verified.dns_records)


def test_teardown_removes_the_alias_before_detaching_the_distribution(infra):
    domain, _token, _validation = _claim(infra)
    _verify(infra, domain)
    order = []
    real_delete = customer_dns.CustomerDns.delete

    def spy_delete(self, zone_id, records, hostname):
        order.append(("dns", sorted(r["type"] for r in records)))
        return real_delete(self, zone_id, records, hostname)

    def detach(_self, _infra, _hostname):
        order.append(("detach",))
        return True

    with patch.object(CustomDomainService, "_detach", detach), \
            patch.object(customer_dns.CustomerDns, "delete", spy_delete), \
            patch.object(custom_domain_cert, "delete_certificate", return_value=True):
        CustomDomainService().delete_domain(infra.user_id, infra.id, domain.id)

    assert order[0] == ("dns", ["A", "AAAA"])
    assert order[1] == ("detach",)
    assert order[2][0] == "dns" and "A" not in order[2][1]
    domain.refresh_from_db()
    assert domain.status == "DISABLED" and domain.dns_records == []


def test_alias_stays_while_its_removal_fails(infra):
    domain, _token, _validation = _claim(infra)
    _verify(infra, domain)
    with patch.object(customer_dns.CustomerDns, "delete", side_effect=RuntimeError("throttled")), \
            patch.object(CustomDomainService, "_detach") as detach:
        CustomDomainService().delete_domain(infra.user_id, infra.id, domain.id)
    detach.assert_not_called()
    domain.refresh_from_db()
    assert domain.status == "DISABLING"
