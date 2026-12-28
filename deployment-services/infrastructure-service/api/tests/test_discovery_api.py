"""Inventory API: viewer-and-up role gate and tenant isolation through org capabilities, the
snapshot cache (TTL, refresh), region scoping, filters and pagination, the demo inventory, and
how a denied section reaches the response."""
import uuid
from datetime import timedelta

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers.registry import ADAPTERS
from api.models.discovery_snapshot import DiscoverySnapshot
from api.services import discovery_service
from api.tests.org_authz_support import (
    add_member,
    call,
    make_infra,
    make_org,
    token_user,
)
from django.utils import timezone

pytestmark = pytest.mark.django_db


def _view():
    from api.views.discovery import infrastructure_inventory

    return infrastructure_inventory


def _summary_view():
    from api.views.discovery import inventory_summary

    return inventory_summary


@pytest.fixture
def demo(orgs_on, settings):
    settings.DEMO_MODE = True
    org = make_org()
    infra = make_infra(organization=org, is_mock=True, region="us-east-1")
    return org, infra


def _member(org, role):
    return token_user(org=org, account_id=add_member(org, role))


# ── authz ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["owner", "admin", "developer", "viewer"])
def test_every_org_role_can_read_the_inventory(factory, demo, role):
    org, infra = demo
    resp = call(factory, _view(), _member(org, role), infra_id=str(infra.id))
    assert resp.status_code == 200, resp.data
    assert resp.data["provider"] == "aws" and resp.data["simulated"] is True
    assert set(resp.data["summary"]) == set(d.CATEGORIES)


@pytest.mark.parametrize("role", ["owner", "admin", "developer", "viewer"])
def test_every_org_role_can_read_the_summary(factory, demo, role):
    org, infra = demo
    resp = call(factory, _summary_view(), _member(org, role))
    assert resp.status_code == 200 and str(infra.id) in resp.data["accounts_unscanned"]


def test_outsider_and_missing_id_are_the_same_404(factory, demo):
    org, infra = demo
    outsider = _member(make_org(), "owner")
    assert call(factory, _view(), outsider, infra_id=str(infra.id)).status_code == 404
    assert call(factory, _view(), _member(org, "owner"), infra_id=str(uuid.uuid4())).status_code == 404
    assert call(factory, _view(), _member(org, "owner"), infra_id="not-a-uuid").status_code == 404


def test_removed_member_gets_404(factory, demo):
    org, infra = demo
    removed = token_user(org=org, account_id=add_member(org, "owner", removed=True))
    assert call(factory, _view(), removed, infra_id=str(infra.id)).status_code == 404


# ── states ───────────────────────────────────────────────────────────────────────

def test_unconnected_infrastructure_is_409(factory, demo):
    org, infra = demo
    infra.is_cloud_authenticated = False
    infra.save(update_fields=["is_cloud_authenticated"])
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 409 and resp.data["code"] == "infrastructure_not_connected"


def test_demo_infrastructure_is_refused_in_production(factory, demo, monkeypatch):
    org, infra = demo
    monkeypatch.setattr("api.services.discovery_service.is_production_deploy", lambda: True)
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 409 and resp.data["code"] == "infrastructure_not_connected"


def test_provider_without_a_port_is_409(factory, demo, monkeypatch):
    org, infra = demo
    monkeypatch.setattr(type(ADAPTERS["aws"]), "discovery_port", lambda self: None)
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 409 and resp.data["code"] == "discovery_unavailable"


# ── demo inventory, filters, pagination ──────────────────────────────────────────

def test_demo_inventory_is_realistic_deterministic_and_marked_simulated(factory, demo):
    org, infra = demo
    first = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id)).data
    again = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id)).data
    assert first["items"] == again["items"] and again["cached"] is True and first["cached"] is False
    assert first["regions_scanned"] == ["us-east-1"] and first["default_regions"] == ["us-east-1"]
    assert "us-west-2" in first["available_regions"]
    assert first["summary"][d.KUBERNETES] >= 1 and first["summary"][d.DATABASES] >= 2
    assert first["partial"] is False and first["denied_actions"] == []
    assert "eks:ListClusters" in first["read_actions"]
    kinds = {item["kind"] for item in first["items"]}
    assert {"eks:cluster", "ecs:cluster", "rds:db", "elasticloadbalancing:loadbalancer"} <= kinds
    everything = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id), path="/x/?page_size=200").data
    assert everything["page"]["total"] == sum(first["summary"].values()) > 50
    for item in everything["items"]:
        assert item["console_url"].startswith("https://") and ".console.aws.amazon.com/" in item["console_url"]
        assert item["region"] in ("us-east-1", "global")
        assert item["region"] == "global" or item["console_url"].startswith(("https://us-east-1.console.aws.amazon.com/", "https://s3.console"))
    assert [s["category"] for s in first["sections"]] == list(d.CATEGORIES)
    labels = {s["category"]: s["label"] for s in first["sections"]}
    assert "EKS" in labels[d.KUBERNETES] and "ECS" in labels[d.CONTAINERS] and "VPC" in labels[d.NETWORKS]
    for section in first["sections"]:
        assert section["access"][0]["status"] == "ok" and section["actions"] and section["unsupported"] is False
    # the multi-VPC fixture: two existing networks, their subnets linked to them, the legacy leaks flagged
    networks = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id), path="/x/?category=networks&page_size=200").data
    vpcs = [i for i in networks["items"] if i["kind"] == "ec2:vpc"]
    subnets = [i for i in networks["items"] if i["kind"] == "ec2:subnet"]
    assert len(vpcs) >= 2 and len(subnets) >= 5  # plus Launchpad's own network when the environment is active
    assert all(s["relations"]["network"][0] in {v["id"] for v in vpcs} for s in subnets)
    assert {"open_to_world", "idle_nat", "unattached_ip", "no_flow_logs", "public_subnet"} <= {f for i in networks["items"] for f in i["flags"]}
    assert first["findings_summary"]["total"] > 10 and first["findings_summary"]["by_severity"]["high"] >= 3


def test_active_environment_rows_are_flagged_launchpad_managed(factory, demo):
    from api.models.database import Database
    from api.models.environment import Environment

    org, infra = demo
    env = Environment.objects.get(infrastructure=infra)
    env.cluster_arn = "arn:aws:ecs:us-east-1:123456789012:cluster/infra-x"
    env.alb_dns = "lp-abc-alb-1234567890.us-east-1.elb.amazonaws.com"
    env.save()
    Database.objects.create(name="orders", environment=env, engine="postgres", engine_version="16",
                            instance_class="db.t4g.micro", allocated_storage=20, status="ACTIVE",
                            organization_id=org.id)
    managed = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id), path="/x/?managed=true&page_size=200").data
    kinds = {i["kind"] for i in managed["items"]}
    assert {"ecs:cluster", "rds:db", "elasticloadbalancing:loadbalancer", "ec2:vpc", "ec2:subnet", "ec2:security-group"} <= kinds
    assert all(i["launchpad_infra_id"] == str(infra.id) for i in managed["items"] if i["kind"] != "iam:role")
    existing = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id), path="/x/?managed=false").data
    assert existing["page"]["total"] >= 4 and not any(i["launchpad_managed"] for i in existing["items"])


def test_filters_and_pagination_apply_to_the_cached_rows(factory, demo):
    org, infra = demo
    user = _member(org, "developer")
    everything = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?page_size=200").data
    total = everything["page"]["total"]
    assert total == sum(everything["summary"].values()) and len(everything["items"]) == total

    only_dbs = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?category=databases").data
    assert only_dbs["page"]["total"] == everything["summary"][d.DATABASES]
    assert all(i["category"] == d.DATABASES for i in only_dbs["items"])

    paged = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?page_size=2&page=2").data
    assert paged["page"] == {"number": 2, "size": 2, "total": total} and len(paged["items"]) == min(2, total - 2)

    name = everything["items"][0]["name"]
    found = call(factory, _view(), user, infra_id=str(infra.id), path=f"/x/?q={name}").data
    assert found["page"]["total"] >= 1 and all(name.lower() in i["name"].lower() or name.lower() in i["id"].lower()
                                              for i in found["items"])
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?category=buckets").status_code == 400
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?managed=maybe").status_code == 400
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?page=x").status_code == 400
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?flag=nope").status_code == 400
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?view=nope").status_code == 400
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?export=xml").status_code == 400


def test_kind_flag_relation_filters_and_sorting(factory, demo):
    org, infra = demo
    user = _member(org, "developer")
    subnets = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?kind=ec2:subnet&sort=name").data
    assert subnets["page"]["total"] >= 5 and all(i["kind"] == "ec2:subnet" for i in subnets["items"])
    assert [i["name"] for i in subnets["items"]] == sorted(i["name"] for i in subnets["items"])
    by_cost = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?sort=-est_monthly_usd&page_size=3").data
    costs = [i["est_monthly_usd"] for i in by_cost["items"]]
    assert costs == sorted(costs, reverse=True) and by_cost["filters"]["sort"] == "-est_monthly_usd"
    open_sg = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?flag=open_to_world").data
    assert open_sg["page"]["total"] == 1 and open_sg["items"][0]["kind"] == "ec2:security-group"
    assert open_sg["items"][0]["details"]["inbound"][0]["source"] == "0.0.0.0/0"
    vpc = subnets["items"][0]["relations"]["network"][0]
    in_vpc = call(factory, _view(), user, infra_id=str(infra.id), path=f"/x/?related_to={vpc}&page_size=200").data
    assert vpc in {i["id"] for i in in_vpc["items"]}
    assert all(i["id"] == vpc or vpc in i["relations"].get("network", []) for i in in_vpc["items"])
    tagged = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?q=team%3D").data
    assert tagged["page"]["total"] >= 1 and all("team" in i["tags"] for i in tagged["items"])


def test_findings_view_lists_signals_most_severe_first(factory, demo):
    org, infra = demo
    user = _member(org, "viewer")
    data = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?view=findings&page_size=200").data
    assert data["summary"]["total"] == data["page"]["total"] > 10
    severities = [f["severity"] for f in data["findings"]]
    rank = {"high": 0, "medium": 1, "low": 2, "info": 3}
    assert [rank[s] for s in severities] == sorted(rank[s] for s in severities)
    flags = {f["flag"] for f in data["findings"]}
    assert {"open_to_world", "public_database", "public_bucket", "idle_nat", "unattached_ip", "no_healthy_targets", "eol_version"} <= flags
    nat = next(f for f in data["findings"] if f["flag"] == "idle_nat")
    assert nat["group"] == "cost" and nat["est_monthly_usd"] == 32.4 and nat["console_url"] and nat["remedy"]
    assert data["summary"]["cost_leak_monthly_usd"] > 50
    cost_only = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?view=findings&group=cost").data
    assert cost_only["page"]["total"] == data["summary"]["by_group"]["cost"]
    assert all(f["group"] == "cost" for f in cost_only["findings"])
    high = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?view=findings&severity=high").data
    assert high["page"]["total"] == data["summary"]["by_severity"]["high"]


def test_topology_view_groups_a_networks_rows_by_subnet(factory, demo):
    org, infra = demo
    user = _member(org, "viewer")
    networks = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?kind=ec2:vpc").data
    prod = next(i for i in networks["items"] if i["attributes"]["default"] == "no" and not i["launchpad_managed"])
    topo = call(factory, _view(), user, infra_id=str(infra.id), path=f"/x/?view=topology&network={prod['id']}").data
    assert topo["network"]["id"] == prod["id"] and len(topo["subnets"]) == 4
    placed = {i["kind"] for s in topo["subnets"] for i in s["items"]}
    assert {"ec2:natgateway", "ec2:instance", "eks:cluster", "rds:db", "elasticloadbalancing:loadbalancer"} <= placed
    unplaced = {i["kind"] for i in topo["unplaced"]}
    assert {"ec2:security-group", "ec2:internet-gateway"} <= unplaced and "ec2:subnet" not in unplaced
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?view=topology&network=vpc-nope").status_code == 404
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?view=topology").status_code == 400


def test_export_csv_and_json_carry_every_filtered_row(factory, demo):
    org, infra = demo
    user = _member(org, "viewer")
    csv_resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?category=networks&export=csv")
    assert csv_resp.status_code == 200 and csv_resp["Content-Type"].startswith("text/csv")
    assert "attachment; filename=\"your-cloud-aws-" in csv_resp["Content-Disposition"]
    lines = csv_resp.content.decode().splitlines()
    header = lines[0].split(",")
    assert header[:4] == ["category", "kind", "name", "id"] and "flags" in header and "tag:team" in header
    networks = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?category=networks&page_size=200").data
    assert len(lines) - 1 == networks["page"]["total"]
    json_resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?export=json")
    assert json_resp.status_code == 200 and "attachment" in json_resp["Content-Disposition"]
    assert len(json_resp.data["items"]) == sum(networks["summary"].values()) and "page" not in json_resp.data


def test_port_that_knows_only_the_core_sections_gets_the_rest_as_unsupported(factory, demo, monkeypatch):
    org, infra = demo
    port = ADAPTERS["aws"].discovery_port()
    seen = {}

    def core_only(self, i, scope):
        seen["categories"] = scope.categories
        return d.build_inventory("aws", i.code, scope, [
            d.Section(category=d.KUBERNETES, label="Kubernetes clusters (EKS)",
                      access=(d.SectionAccess(category=d.KUBERNETES, status=d.ACCESS_OK, region="us-east-1"),)),
        ], labels=self.section_labels(), simulated=True)

    monkeypatch.setattr(type(port), "demo_inventory", core_only)
    monkeypatch.setattr(type(port), "supported_categories", lambda self: d.CORE_CATEGORIES)
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 200 and seen["categories"] == d.CORE_CATEGORIES
    assert [s["category"] for s in resp.data["sections"]] == list(d.CATEGORIES)
    networks = next(s for s in resp.data["sections"] if s["category"] == d.NETWORKS)
    assert networks["unsupported"] is True and networks["access"][0]["status"] == "unsupported"
    assert "does not list networks" in networks["access"][0]["message"].lower()
    assert resp.data["partial"] is False and resp.data["denied_actions"] == []


# ── regions ──────────────────────────────────────────────────────────────────────

def test_regions_are_the_infrastructures_plus_the_users_from_the_catalog_and_capped(factory, demo, settings):
    org, infra = demo
    user = _member(org, "viewer")
    resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?regions=eu-west-1,us-east-1")
    assert resp.status_code == 200 and resp.data["regions_scanned"] == ["us-east-1", "eu-west-1"]
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?regions=mars-1").status_code == 400
    settings.DISCOVERY_MAX_REGIONS = 2
    resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?regions=eu-west-1,eu-west-2")
    assert resp.status_code == 400 and "at most 2" in resp.data["error"]


def test_each_region_set_has_its_own_snapshot(factory, demo):
    org, infra = demo
    user = _member(org, "viewer")
    call(factory, _view(), user, infra_id=str(infra.id))
    call(factory, _view(), user, infra_id=str(infra.id), path="/x/?regions=eu-west-1")
    keys = sorted(DiscoverySnapshot.objects.filter(infrastructure=infra).values_list("regions_key", flat=True))
    assert keys == ["us-east-1", "us-east-1,eu-west-1"]


# ── cache and refresh ────────────────────────────────────────────────────────────

def test_snapshot_is_served_until_its_ttl_then_reread(factory, demo, settings, monkeypatch):
    org, infra = demo
    user = _member(org, "viewer")
    calls = []
    port = ADAPTERS["aws"].discovery_port()
    original = type(port).demo_inventory
    monkeypatch.setattr(type(port), "demo_inventory", lambda self, i, s: calls.append(1) or original(self, i, s))

    assert call(factory, _view(), user, infra_id=str(infra.id)).data["cached"] is False
    assert call(factory, _view(), user, infra_id=str(infra.id)).data["cached"] is True
    assert len(calls) == 1
    DiscoverySnapshot.objects.update(fetched_at=timezone.now() - timedelta(seconds=settings.DISCOVERY_CACHE_TTL_SECONDS + 1))
    assert call(factory, _view(), user, infra_id=str(infra.id)).data["cached"] is False
    assert len(calls) == 2


def test_refresh_rereads_under_its_own_budget(factory, demo, monkeypatch):
    org, infra = demo
    user = _member(org, "viewer")
    call(factory, _view(), user, infra_id=str(infra.id))
    budget_calls = []
    monkeypatch.setattr("api.views.discovery.customer_call_budget",
                        lambda user_id, bucket, limit, window: budget_calls.append(bucket) or None)
    resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?refresh=1")
    assert resp.status_code == 200 and resp.data["cached"] is False and budget_calls == ["discovery-refresh"]

    monkeypatch.setattr("api.views.discovery.customer_call_budget", lambda *a, **k: 42)
    resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?refresh=1")
    assert resp.status_code == 429 and resp.data["code"] == "refresh_too_soon" and resp["Retry-After"] == "42"


# ── denied reads reach the response as data ──────────────────────────────────────

def test_denied_section_is_reported_with_the_actions_to_grant(factory, demo, monkeypatch):
    org, infra = demo
    port = ADAPTERS["aws"].discovery_port()
    denied = d.SectionAccess(category=d.KUBERNETES, status=d.ACCESS_DENIED, region="us-east-1",
                             actions=port.actions_for(d.KUBERNETES), message="AccessDeniedException")

    def partial(self, i, scope):
        return d.build_inventory("aws", i.code, scope, [
            d.Section(category=d.KUBERNETES, label="Kubernetes clusters (EKS)", access=(denied,)),
        ], labels=self.section_labels(), simulated=True)

    monkeypatch.setattr(type(port), "demo_inventory", partial)
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 200 and resp.data["partial"] is True
    k8s = next(s for s in resp.data["sections"] if s["category"] == d.KUBERNETES)
    assert k8s["denied"] is True and k8s["access"][0]["status"] == "denied"
    assert resp.data["denied_actions"] == list(port.actions_for(d.KUBERNETES))


def test_real_read_failures_are_502_and_never_cached(factory, orgs_on, settings, monkeypatch):
    settings.DEMO_MODE = False
    org = make_org()
    infra = make_infra(organization=org, is_mock=False, region="us-east-1")
    monkeypatch.setattr(type(ADAPTERS["aws"]), "discovery_credentials",
                        lambda self, i: (_ for _ in ()).throw(RuntimeError("sts down")))
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 502 and resp.data["code"] == "discovery_failed"
    assert not DiscoverySnapshot.objects.filter(infrastructure=infra).exists()


# ── organization summary ─────────────────────────────────────────────────────────

def test_org_summary_counts_cached_snapshots_only(factory, demo):
    org, infra = demo
    other = make_infra(organization=org, is_mock=True, region="us-west-2")
    foreign = make_infra(organization=make_org(), is_mock=True, region="us-west-2")
    user = _member(org, "viewer")
    before = call(factory, _summary_view(), user).data
    assert before["accounts_scanned"] == 0 and sorted(before["accounts_unscanned"]) == sorted([str(infra.id), str(other.id)])
    assert sum(before["counts"].values()) == 0

    call(factory, _view(), user, infra_id=str(infra.id))
    call(factory, _view(), user, infra_id=str(other.id))
    after = call(factory, _summary_view(), user).data
    assert after["accounts_scanned"] == 2 and after["accounts_unscanned"] == []
    assert after["counts"][d.KUBERNETES] >= 2 and after["simulated"] is True
    assert after["existing"] + after["launchpad_managed"] == sum(after["counts"].values())
    assert not DiscoverySnapshot.objects.filter(infrastructure=foreign).exists()


def test_service_filters_and_pagination_helpers():
    scope = d.DiscoveryScope(regions=("r1", "r2"))
    items = [
        d.InventoryItem(id=f"a{i}", kind="eks:cluster", category=d.KUBERNETES, name=f"cluster-{i}",
                        region="r1" if i % 2 else "r2", launchpad_managed=bool(i % 3))
        for i in range(7)
    ]
    inventory = d.build_inventory("aws", "1", scope, [d.Section(category=d.KUBERNETES, label="k", items=tuple(items))])
    assert len(discovery_service.filter_items(inventory, region="r1")) == 3
    assert len(discovery_service.filter_items(inventory, managed=False)) == 3
    assert [i.id for i in discovery_service.filter_items(inventory, query="CLUSTER-4")] == ["a4"]
    page = discovery_service.paginate(items, page=3, page_size=3)
    assert page["number"] == 3 and page["total"] == 7 and [i.id for i in page["items"]] == ["a6"]
    assert discovery_service.paginate(items, page=0, page_size=10**6)["size"] == discovery_service.MAX_PAGE_SIZE


def test_capabilities_say_which_providers_can_be_inventoried(settings):
    from api.cloud_providers.registry import provider_capabilities

    settings.DEMO_MODE = True
    flags = {p["id"]: p["discovery"] for p in provider_capabilities()}
    assert flags["aws"] is True
    assert set(flags) == set(ADAPTERS) and all(isinstance(v, bool) for v in flags.values())


def test_provider_that_cannot_be_reached_right_now_is_409(factory, orgs_on, settings, monkeypatch):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    settings.DEMO_MODE = False
    org = make_org()
    infra = make_infra(organization=org, is_mock=False, region="us-east-1")
    monkeypatch.setattr(type(ADAPTERS["aws"]), "discovery_credentials",
                        lambda self, i: (_ for _ in ()).throw(ProvisioningUnavailable("trust not proven yet")))
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 409 and resp.data["code"] == "discovery_unavailable"
    assert "trust not proven yet" in resp.data["error"]
    assert not DiscoverySnapshot.objects.filter(infrastructure=infra).exists()


def test_cached_only_answers_204_until_a_read_happened(factory, demo):
    org, infra = demo
    user = _member(org, "viewer")
    assert call(factory, _view(), user, infra_id=str(infra.id), path="/x/?cached=1").status_code == 204
    assert not DiscoverySnapshot.objects.filter(infrastructure=infra).exists()
    call(factory, _view(), user, infra_id=str(infra.id))
    resp = call(factory, _view(), user, infra_id=str(infra.id), path="/x/?cached=1&page_size=1")
    assert resp.status_code == 200 and resp.data["cached"] is True and len(resp.data["items"]) == 1


def test_a_failed_read_never_marks_the_infrastructure_disconnected(factory, orgs_on, settings, monkeypatch):
    """Discovery sessions bypass authenticate_infrastructure, which records STS failures on the
    row; a viewer opening the inventory during an STS blip must not flip the connection state."""
    from botocore.exceptions import ClientError

    settings.DEMO_MODE = False
    org = make_org()
    infra = make_infra(organization=org, is_mock=False, region="us-east-1", metadata={"aws_region": "us-east-1"})
    seen = {}

    def failing_assume(i, duration, **kwargs):
        seen["duration"] = duration
        seen["session"] = kwargs.get("session_name")
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}}, "AssumeRole")

    monkeypatch.setattr("api.cloud_providers.aws.trust.assume", failing_assume)
    resp = call(factory, _view(), _member(org, "viewer"), infra_id=str(infra.id))
    assert resp.status_code == 502 and resp.data["code"] == "discovery_failed"
    assert seen == {"duration": 900, "session": f"launchpad-inventory-{infra.id}"}
    infra.refresh_from_db()
    assert infra.is_cloud_authenticated is True and infra.metadata == {"aws_region": "us-east-1"}


def test_real_infrastructure_without_a_region_scans_nothing_by_default():
    import types

    adapter = ADAPTERS["aws"]
    assert adapter.discovery_regions(types.SimpleNamespace(region=None, is_mock=False, metadata={})) == ()
    assert adapter.discovery_regions(types.SimpleNamespace(region=None, is_mock=True, metadata={})) == ("us-west-2",)
    assert adapter.discovery_regions(types.SimpleNamespace(region="eu-west-1", is_mock=False, metadata={})) == ("eu-west-1",)
