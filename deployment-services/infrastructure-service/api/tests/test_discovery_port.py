"""The discovery port and its normalized inventory: the contract every provider's read-only
discovery adapter builds on (docs/DISCOVERY.md)."""
import types

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers.registry import ADAPTERS, discovery_providers


def _infra(code="123456789012", region="us-east-2"):
    return types.SimpleNamespace(id="0193a4f0-1111-7000-8000-000000000001", code=code, region=region, metadata={}, is_mock=False)


def _scope(**extra):
    return d.DiscoveryScope(regions=("us-east-2",), **extra)


def test_scope_validates_categories_and_tracks_its_deadline():
    scope = _scope(timeout_seconds=30)
    assert scope.regions == ("us-east-2",) and scope.categories == d.CATEGORIES
    assert 0 < scope.remaining_seconds() <= 30 and not scope.expired()
    assert d.DiscoveryScope(regions=(), timeout_seconds=0).expired()
    with pytest.raises(ValueError):
        d.DiscoveryScope(regions=(), categories=("buckets",))


def test_items_carry_no_secret_looking_attributes_and_only_integer_counts():
    item = d.InventoryItem(id="arn:x", kind="eks:cluster", category=d.KUBERNETES, name="prod",
                           counts={"nodes": 3}, attributes={"mode": "standard"})
    assert item.access == d.ITEM_ACCESS_FULL
    for key in ("kubeconfig", "db_password", "SecretArn", "env_vars", "access_token"):
        with pytest.raises(ValueError):
            d.InventoryItem(id="x", kind="k", category=d.DATABASES, name="n", attributes={key: "v"})
    with pytest.raises(TypeError):
        d.InventoryItem(id="x", kind="k", category=d.DATABASES, name="n", counts={"nodes": "3"})
    with pytest.raises(TypeError):
        d.InventoryItem(id="x", kind="k", category=d.DATABASES, name="n", attributes={"engine": 15})
    with pytest.raises(ValueError):
        d.InventoryItem(id="x", kind="k", category="buckets", name="n")
    with pytest.raises(ValueError):
        d.InventoryItem(id="x", kind="k", category=d.CONTAINERS, name="n", access="none")


def test_section_refuses_items_of_another_category_and_reports_denial():
    item = d.InventoryItem(id="x", kind="rds:db", category=d.DATABASES, name="n")
    with pytest.raises(ValueError):
        d.Section(category=d.KUBERNETES, label="k", items=(item,))
    denied = d.SectionAccess(category=d.DATABASES, status=d.ACCESS_DENIED, region="us-east-2",
                             actions=("rds:DescribeDBInstances",), message="AccessDenied")
    section = d.Section(category=d.DATABASES, label="Databases", items=(item,), access=(denied,))
    assert section.denied
    with pytest.raises(ValueError):
        d.SectionAccess(category=d.DATABASES, status="nope")


def test_inventory_round_trips_through_a_dict_and_summarises_counts():
    scope = _scope()
    cluster = d.InventoryItem(
        id="arn:aws:eks:us-east-2:123456789012:cluster/prod", kind="eks:cluster", category=d.KUBERNETES,
        name="prod", region="us-east-2", status="ACTIVE", version="1.31", created_at="2025-03-01T00:00:00+00:00",
        console_url="https://console.aws.amazon.com/eks/home?region=us-east-2#/clusters/prod",
        counts={"nodes": 3, "node_groups": 1}, attributes={"mode": "standard"}, est_monthly_usd=73.0,
        cost_note="control plane only",
    )
    lb_access = d.SectionAccess(category=d.LOAD_BALANCERS, status=d.ACCESS_DENIED, region="us-east-2",
                                actions=("elasticloadbalancing:DescribeLoadBalancers",), message="AccessDenied")
    inventory = d.build_inventory("aws", "123456789012", scope, [
        d.Section(category=d.KUBERNETES, label="Kubernetes clusters (EKS)", items=(cluster,),
                  access=(d.SectionAccess(category=d.KUBERNETES, status=d.ACCESS_OK, region="us-east-2"),)),
        d.Section(category=d.LOAD_BALANCERS, label="Load balancers", access=(lb_access,)),
    ])
    assert [s.category for s in inventory.sections] == list(d.CATEGORIES)
    assert inventory.partial is True and inventory.simulated is False
    assert inventory.summary() == {**dict.fromkeys(d.CATEGORIES, 0), d.KUBERNETES: 1}
    assert inventory.section(d.CONTAINERS).label == d.DEFAULT_SECTION_LABELS[d.CONTAINERS]

    data = inventory.to_dict()
    k8s = next(s for s in data["sections"] if s["category"] == d.KUBERNETES)
    assert k8s["items"][0]["counts"] == {"nodes": 3, "node_groups": 1}
    assert d.Inventory.from_dict(data) == inventory


def test_build_inventory_is_not_partial_when_every_read_is_ok():
    inventory = d.build_inventory("gcp", "my-project", _scope(), [
        d.Section(category=c, label=c, access=(d.SectionAccess(category=c, status=d.ACCESS_OK),))
        for c in d.CATEGORIES
    ])
    assert inventory.partial is False
    # A provider with no such service answers "unsupported": definitive, so not partial.
    unsupported = d.build_inventory("byo", "cluster", _scope(), [
        d.Section(category=d.DATABASES, label="d",
                  access=(d.SectionAccess(category=d.DATABASES, status=d.ACCESS_UNSUPPORTED, message="no managed databases"),)),
    ])
    assert unsupported.partial is False
    with pytest.raises(ValueError):
        d.Inventory(provider="gcp", account_id="p", regions_scanned=(), sections=(
            d.Section(category=d.DATABASES, label="a"), d.Section(category=d.DATABASES, label="b"),
        ))


def test_default_port_has_no_real_path_but_an_empty_simulated_inventory():
    port = d.DiscoveryPort()
    port.provider_id = "example"
    with pytest.raises(d.DiscoveryUnavailable):
        port.discover(_infra(), {}, _scope())
    demo = port.demo_inventory(_infra(code="acct"), _scope())
    assert demo.simulated is True and demo.account_id == "acct" and demo.summary() == dict.fromkeys(d.CATEGORIES, 0)
    assert port.required_actions() == () and port.actions_for(d.KUBERNETES) == ()
    assert port.section_labels() == d.DEFAULT_SECTION_LABELS


def test_every_adapter_exposes_the_discovery_hooks():
    for provider_id, adapter in ADAPTERS.items():
        port = adapter.discovery_port()
        assert port is None or isinstance(port, d.DiscoveryPort), provider_id
        if port is not None:
            assert port.provider_id == provider_id
            assert set(port.section_labels()) <= set(d.CATEGORIES) and set(d.CORE_CATEGORIES) <= set(port.section_labels())
            assert set(port.supported_categories()) == set(port.section_labels())
            assert all(isinstance(a, str) and ":" in a or "/" in a or "." in a for a in port.required_actions())
        assert adapter.discovers() is (port is not None)
        assert adapter.discovery_regions(_infra(region="r1")) == ("r1",)
        fallback = adapter.discovery_regions(_infra(region=None))
        assert fallback == () or (len(fallback) == 1 and fallback[0] in adapter.catalog.region_ids())
    assert discovery_providers() == sorted(p for p, a in ADAPTERS.items() if a.discovers())
