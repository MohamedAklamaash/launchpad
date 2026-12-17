"""AWS DiscoveryPort against stubbed clients: every read is list/describe, denials become section
data, a cluster whose describe is denied stays listed as limited, tags decide launchpad_managed,
and nothing secret-shaped is carried."""
import types
from datetime import UTC, datetime
from typing import ClassVar

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers.aws.discovery import ACTIONS, AwsDiscoveryPort
from botocore.exceptions import ClientError

CREDS = {"AWS_ACCESS_KEY_ID": "AKIA", "AWS_SECRET_ACCESS_KEY": "s", "AWS_SESSION_TOKEN": "t"}
REGION = "us-east-2"
NOW = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)


def _denied(op):
    return ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, op)


class _Paginator:
    def __init__(self, pages):
        self._pages = pages

    def paginate(self, **kwargs):
        pages = self._pages(**kwargs) if callable(self._pages) else self._pages
        yield from pages


class _Client:
    """A boto3-like client built from {operation: result-or-callable}. Paginated operations
    take a list of pages. Records every operation name, so a test can prove nothing but
    list/describe was called."""

    calls: ClassVar[list] = []

    def __init__(self, ops):
        self._ops = ops

    def get_paginator(self, operation):
        self.calls.append(operation)
        value = self._ops[operation]
        if isinstance(value, Exception):
            def raise_it(**kwargs):
                raise value
            return _Paginator(raise_it)
        return _Paginator(value)

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._ops:
            raise AttributeError(name)

        def call(**kwargs):
            self.calls.append(name)
            value = self._ops[name]
            if isinstance(value, Exception):
                raise value
            return value(**kwargs) if callable(value) else value
        return call


def _port(clients, monkeypatch):
    port = AwsDiscoveryPort()
    _Client.calls = []
    monkeypatch.setattr(port, "_session", lambda credentials, region: types.SimpleNamespace(region=region))
    monkeypatch.setattr(port, "_client", lambda session, service, scope: clients[service])
    return port


def _happy_clients():
    return {
        "eks": _Client({
            "list_clusters": [{"clusters": ["prod", "lp-infra"]}],
            "describe_cluster": lambda name: {"cluster": {
                "name": name, "arn": f"arn:aws:eks:{REGION}:1:cluster/{name}", "status": "ACTIVE", "version": "1.31",
                "createdAt": NOW, "tags": {"launchpad:infra": "0193-infra"} if name == "lp-infra" else {"team": "a"},
                "computeConfig": {"enabled": name == "lp-infra"},
            }},
            "list_nodegroups": [{"nodegroups": ["ng-a", "ng-b"]}],
            "describe_nodegroup": lambda clusterName, nodegroupName: {"nodegroup": {"scalingConfig": {"desiredSize": 2}}},
            "list_fargate_profiles": [{"fargateProfileNames": ["fp"]}],
        }),
        "ecs": _Client({
            "list_clusters": [{"clusterArns": [f"arn:aws:ecs:{REGION}:1:cluster/legacy"]}],
            "describe_clusters": {"clusters": [{
                "clusterArn": f"arn:aws:ecs:{REGION}:1:cluster/legacy", "clusterName": "legacy", "status": "ACTIVE",
                "runningTasksCount": 3, "activeServicesCount": 2, "registeredContainerInstancesCount": 0,
                "tags": [{"key": "ManagedBy", "value": "launchpad"}],
            }]},
        }),
        "rds": _Client({
            "describe_db_instances": [{"DBInstances": [{
                "DBInstanceIdentifier": "orders", "DBInstanceArn": f"arn:aws:rds:{REGION}:1:db:orders",
                "DBInstanceStatus": "available", "Engine": "postgres", "EngineVersion": "16.4",
                "DBInstanceClass": "db.t4g.micro", "InstanceCreateTime": NOW, "MasterUsername": "admin",
                "Endpoint": {"Address": "orders.x.rds.amazonaws.com"}, "TagList": [],
            }]}],
            "describe_db_clusters": [{"DBClusters": [{
                "DBClusterIdentifier": "docs", "DBClusterArn": f"arn:aws:rds:{REGION}:1:cluster:docs", "Status": "available",
                "Engine": "docdb", "EngineVersion": "5.0.0", "ClusterCreateTime": NOW,
                "DBClusterMembers": [{}, {}], "TagList": [{"Key": "launchpad:managed", "Value": "true"}],
            }]}],
        }),
        "elasticache": _Client({
            "describe_replication_groups": [{"ReplicationGroups": [{
                "ReplicationGroupId": "sessions", "ARN": f"arn:aws:elasticache:{REGION}:1:replicationgroup:sessions",
                "Status": "available", "MemberClusters": ["a", "b"], "CacheNodeType": "cache.t4g.micro",
                "ReplicationGroupCreateTime": NOW, "AuthTokenEnabled": True,
            }]}],
        }),
        "elbv2": _Client({
            "describe_load_balancers": [{"LoadBalancers": [{
                "LoadBalancerArn": f"arn:aws:elasticloadbalancing:{REGION}:1:loadbalancer/app/web/abc",
                "LoadBalancerName": "web", "DNSName": "web-1.elb.amazonaws.com", "Type": "application",
                "Scheme": "internet-facing", "State": {"Code": "active"}, "CreatedTime": NOW,
            }]}],
            "describe_tags": {"TagDescriptions": [{
                "ResourceArn": f"arn:aws:elasticloadbalancing:{REGION}:1:loadbalancer/app/web/abc",
                "Tags": [{"Key": "launchpad:infra", "Value": "0193-infra"}],
            }]},
        }),
    }


def _infra():
    return types.SimpleNamespace(id="0193-infra", code="123456789012", region=REGION)


def test_happy_path_normalises_every_service(monkeypatch):
    port = _port(_happy_clients(), monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,)))

    assert inventory.partial is False and inventory.simulated is False
    assert inventory.regions_scanned == (REGION,) and inventory.account_id == "123456789012"
    assert inventory.summary() == {d.KUBERNETES: 2, d.CONTAINERS: 1, d.DATABASES: 3, d.LOAD_BALANCERS: 1}
    for section in inventory.sections:
        assert [a.status for a in section.access] == [d.ACCESS_OK]

    k8s = {i.name: i for i in inventory.section(d.KUBERNETES).items}
    assert k8s["prod"].launchpad_managed is False and k8s["prod"].version == "1.31"
    assert k8s["prod"].counts == {"node_groups": 2, "nodes": 4, "fargate_profiles": 1}
    assert k8s["prod"].created_at == "2025-03-01T12:00:00+00:00"
    assert k8s["prod"].console_url == f"https://{REGION}.console.aws.amazon.com/eks/home?region={REGION}#/clusters/prod"
    assert k8s["lp-infra"].launchpad_managed is True and k8s["lp-infra"].launchpad_infra_id == "0193-infra"
    assert k8s["lp-infra"].attributes == {"mode": "auto"} and k8s["lp-infra"].est_monthly_usd == 73.0

    ecs = inventory.section(d.CONTAINERS).items[0]
    assert ecs.launchpad_managed is True and ecs.counts["tasks"] == 3 and ecs.est_monthly_usd == 27.0

    dbs = {i.name: i for i in inventory.section(d.DATABASES).items}
    assert dbs["orders"].attributes == {"engine": "postgres", "instance_class": "db.t4g.micro"}
    assert dbs["orders"].est_monthly_usd == 13.8 and dbs["orders"].launchpad_managed is False
    assert dbs["docs"].kind == "rds:cluster" and dbs["docs"].counts == {"members": 2} and dbs["docs"].launchpad_managed
    assert dbs["sessions"].counts == {"nodes": 2} and dbs["sessions"].est_monthly_usd == 22.8
    for item in dbs.values():
        assert not any(k in item.attributes for k in ("Endpoint", "MasterUsername", "AuthTokenEnabled", "dns_name"))

    lb = inventory.section(d.LOAD_BALANCERS).items[0]
    assert lb.launchpad_managed and lb.attributes["scheme"] == "internet-facing" and lb.est_monthly_usd == 16.4

    assert all(op.startswith(("list_", "describe_")) for op in _Client.calls), _Client.calls


def test_denied_service_is_section_data_and_the_others_still_fill(monkeypatch):
    clients = _happy_clients()
    clients["rds"] = _Client({"describe_db_instances": _denied("DescribeDBInstances"),
                              "describe_db_clusters": _denied("DescribeDBClusters")})
    clients["elbv2"] = _Client({"describe_load_balancers": ClientError(
        {"Error": {"Code": "Throttling", "Message": "slow down"}}, "DescribeLoadBalancers")})
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,)))

    assert inventory.partial is True
    databases = inventory.section(d.DATABASES)
    assert databases.items == () and databases.denied
    assert databases.access[0].actions == ACTIONS[d.DATABASES] and "AccessDeniedException" in databases.access[0].message
    lbs = inventory.section(d.LOAD_BALANCERS)
    assert lbs.access[0].status == d.ACCESS_ERROR and "Throttling" in lbs.access[0].message
    assert inventory.summary()[d.KUBERNETES] == 2 and inventory.summary()[d.CONTAINERS] == 1


def test_cluster_whose_describe_is_denied_stays_listed_as_limited(monkeypatch):
    clients = _happy_clients()
    clients["eks"] = _Client({"list_clusters": [{"clusters": ["prod"]}], "describe_cluster": _denied("DescribeCluster")})
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.KUBERNETES,)))
    [cluster] = inventory.section(d.KUBERNETES).items
    assert cluster.access == d.ITEM_ACCESS_LIMITED and cluster.status is None and cluster.name == "prod"
    assert inventory.section(d.KUBERNETES).access[0].status == d.ACCESS_OK
    assert inventory.sections == (inventory.section(d.KUBERNETES),)


def test_scans_each_requested_region_and_nothing_else(monkeypatch):
    seen = []
    clients = _happy_clients()
    port = _port(clients, monkeypatch)
    monkeypatch.setattr(port, "_session", lambda credentials, region: seen.append(region) or region)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=("us-east-2", "eu-west-1"), categories=(d.CONTAINERS,)))
    assert sorted(seen) == ["eu-west-1", "us-east-2"]
    assert [a.region for a in inventory.section(d.CONTAINERS).access] == ["us-east-2", "eu-west-1"]
    assert {i.region for i in inventory.section(d.CONTAINERS).items} == {"us-east-2", "eu-west-1"}


def test_row_cap_truncates_a_section(monkeypatch):
    clients = _happy_clients()
    clients["ecs"] = _Client({
        "list_clusters": [{"clusterArns": [f"arn:aws:ecs:{REGION}:1:cluster/c{i}" for i in range(5)]}],
        "describe_clusters": lambda clusters, include: {"clusters": [
            {"clusterArn": arn, "clusterName": arn.rsplit("/", 1)[-1], "status": "ACTIVE", "tags": []} for arn in clusters
        ]},
    })
    port = _port(clients, monkeypatch)
    scope = d.DiscoveryScope(regions=(REGION,), categories=(d.CONTAINERS,), max_items_per_section=2)
    section = port.discover(_infra(), CREDS, scope).section(d.CONTAINERS)
    assert len(section.items) == 2 and section.truncated is True


def test_exhausted_time_budget_marks_sections_timed_out(monkeypatch):
    import threading

    clients = _happy_clients()
    port = _port(clients, monkeypatch)
    gate = threading.Event()
    monkeypatch.setattr(port, "_read_eks", lambda session, region, scope: gate.wait(2) and [])
    scope = d.DiscoveryScope(regions=(REGION,), categories=(d.KUBERNETES, d.CONTAINERS), timeout_seconds=0.2)
    inventory = port.discover(_infra(), CREDS, scope)
    gate.set()
    assert inventory.section(d.KUBERNETES).access[0].status == d.ACCESS_TIMEOUT
    assert inventory.section(d.CONTAINERS).access[0].status == d.ACCESS_OK and inventory.partial


def test_required_actions_are_read_only_and_cover_every_section():
    port = AwsDiscoveryPort()
    actions = port.required_actions()
    assert actions and all(a.split(":")[1].startswith(("List", "Describe")) for a in actions)
    for category in d.CATEGORIES:
        assert port.actions_for(category) and set(port.actions_for(category)) <= set(actions)
    assert set(port.section_labels()) == set(d.CATEGORIES)


@pytest.mark.django_db
def test_demo_inventory_never_touches_boto(monkeypatch):
    from api.tests.org_authz_support import make_infra, make_org

    monkeypatch.setattr("boto3.Session", lambda *a, **k: (_ for _ in ()).throw(AssertionError("boto3 used in demo")))
    infra = make_infra(organization=make_org(), is_mock=True, region=REGION)
    inventory = AwsDiscoveryPort().demo_inventory(infra, d.DiscoveryScope(regions=(REGION,)))
    assert inventory.simulated and inventory.partial is False and sum(inventory.summary().values()) >= 4
    assert d.Inventory.from_dict(inventory.to_dict()) == inventory
