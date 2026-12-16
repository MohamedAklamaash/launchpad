"""BYO DiscoveryPort over a fake transport: namespace reads with the Role alone, cluster-wide reads
only when the optional ClusterRole answers, denials as data naming the grant, no env or annotation
copied, bounded pages, and a deterministic simulated inventory in both scopes."""
import json
import types

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers.byo import discovery as byo
from api.cloud_providers.byo import policy_data
from api.cloud_providers.registry import adapter_for

INFRA_ID = "0193a5b2-7c41-7d3e-9f00-112233445566"
NS = "launchpad"
SECRET_MARKERS = ("SUPERSECRET", "last-applied-configuration", "DB_PASSWORD", "kubectl.kubernetes.io")


def _infra(discovery_scope="namespace", **identity):
    return types.SimpleNamespace(
        id=INFRA_ID, code="prod-eu", region=None, compute_type="byo_k8s", is_mock=False,
        provider_identity={"server": "https://k8s.acme.example:6443", "namespace": NS, "ingress_class": "nginx",
                           "discovery_scope": discovery_scope, **identity},
    )


def _obj(kind, name, namespace=None, labels=None, spec=None, status=None):
    meta = {"name": name, "creationTimestamp": "2024-05-01T10:00:00Z", "labels": labels or {},
            "annotations": {"kubectl.kubernetes.io/last-applied-configuration": "{\"env\": \"SUPERSECRET\"}"}}
    if namespace:
        meta["namespace"] = namespace
    return {"kind": kind, "metadata": meta, "spec": spec or {}, "status": status or {}}


def _deployment(name, namespace, replicas=2, ready=2, labels=None):
    return _obj("Deployment", name, namespace, labels, spec={
        "replicas": replicas,
        "template": {"spec": {"containers": [{"name": "app", "image": f"ghcr.io/acme/{name}:1.2.3",
                                               "env": [{"name": "DB_PASSWORD", "value": "SUPERSECRET"}]}],
                              "volumes": [{"name": "s", "secret": {"secretName": "SUPERSECRET"}}]}},
    }, status={"readyReplicas": ready})


OWN = {"launchpad.dev/managed": "true", "launchpad.dev/infra": INFRA_ID, "launchpad.dev/app": "web"}
NODE = {"metadata": {"name": "node-1"}, "status": {"conditions": [{"type": "Ready", "status": "True"}],
                                                   "nodeInfo": {"containerRuntimeVersion": "containerd://1.7.22", "osImage": "Ubuntu 22.04",
                                                                "kubeletVersion": "v1.31.2"},
                                                   "images": [{"names": ["SUPERSECRET-private-image"]}]}}

ROUTES_NAMESPACE = {
    "/version": {"gitVersion": "v1.31.2"},
    f"/apis/apps/v1/namespaces/{NS}/deployments": {"items": [_deployment("web", NS, labels=OWN)]},
    f"/apis/apps/v1/namespaces/{NS}/statefulsets": {"items": []},
    f"/apis/apps/v1/namespaces/{NS}/daemonsets": {"items": []},
    f"/api/v1/namespaces/{NS}/services": {"items": [_obj("Service", "web", NS, OWN, spec={"type": "ClusterIP", "ports": [{"port": 80}]})]},
    f"/apis/networking.k8s.io/v1/namespaces/{NS}/ingresses": {"items": [_obj(
        "Ingress", "web", NS, OWN, spec={"ingressClassName": "nginx", "rules": [{"host": "web.acme.example"}], "tls": [{"hosts": ["web.acme.example"]}]},
        status={"loadBalancer": {"ingress": [{"hostname": "lb.acme.example"}]}})]},
}
ROUTES_CLUSTER = {
    "/api/v1/nodes": {"items": [NODE, {**NODE, "metadata": {"name": "node-2"}, "status": {"conditions": [{"type": "Ready", "status": "False"}]}}]},
    "/api/v1/namespaces": {"items": [_obj("Namespace", NS, labels=OWN, status={"phase": "Active"}),
                                     _obj("Namespace", "payments", status={"phase": "Active"}),
                                     _obj("Namespace", "kube-system", status={"phase": "Active"})]},
    "/apis/apps/v1/deployments": {"items": [_deployment("web", NS, labels=OWN), _deployment("payments-api", "payments", 3, 3), _deployment("coredns", "kube-system", 2, 1)]},
    "/api/v1/services": {"items": [_obj("Service", "web", NS, OWN, spec={"type": "ClusterIP"}),
                                   _obj("Service", "ingress-nginx-controller", "ingress-nginx", spec={"type": "LoadBalancer", "ports": [{}, {}]},
                                        status={"loadBalancer": {"ingress": [{"ip": "203.0.113.9"}]}}),
                                   _obj("Service", "payments-api", "payments", spec={"type": "ClusterIP"}),
                                   _obj("Service", "shop-edge", "payments", spec={"type": "NodePort", "ports": [{}]})]},
    "/apis/networking.k8s.io/v1/ingresses": {"items": [_obj("Ingress", "web", NS, OWN), _obj("Ingress", "shop", "payments", spec={"rules": [{"host": "shop.acme.example"}]})]},
}


class FakeTransport:
    """Answers GETs from a route table; a path with no route is 403 (what RBAC says to a
    namespace-scoped token asking for a cluster-wide list)."""

    def __init__(self, routes, *, status_for_unknown=403):
        self.routes = routes
        self.calls = []
        self.status_for_unknown = status_for_unknown
        self.entered = 0

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *exc):
        return False

    def request(self, method, path, params=None, body=None):
        self.calls.append((method, path, dict(params or {})))
        assert method == "GET" and body is None, "discovery only reads"
        if path in self.routes:
            return 200, self.routes[path]
        return self.status_for_unknown, {"kind": "Status", "reason": "Forbidden", "message": "forbidden: SUPERSECRET details"}


def _port(transport):
    return byo.ByoDiscovery(adapter_for("byo"), reader_factory=lambda infra, scope: byo.ClusterReader(transport, scope))


def _discover(transport, infra=None, scope=None):
    return _port(transport).discover(infra or _infra(), {}, scope or d.DiscoveryScope(regions=()))


def test_namespace_token_sees_its_namespace_and_says_what_it_cannot_see():
    transport = FakeTransport(ROUTES_NAMESPACE)
    inventory = _discover(transport)
    assert inventory.provider == "byo" and inventory.account_id == "prod-eu" and inventory.partial
    assert transport.entered == 1, "one connection for the whole run"

    cluster = inventory.section(d.KUBERNETES)
    assert [i.kind for i in cluster.items] == ["k8s:cluster"]
    own = cluster.items[0]
    assert own.version == "v1.31.2" and own.access == d.ITEM_ACCESS_LIMITED and own.counts == {} and own.attributes == {"namespace": NS}
    denied = [a for a in cluster.access if a.status == d.ACCESS_DENIED]
    assert [a.actions for a in denied] == [("list core/nodes [cluster-wide]",), ("list core/namespaces [cluster-wide]",)]
    assert "SUPERSECRET" not in (denied[0].message or "")

    workloads = inventory.section(d.CONTAINERS)
    assert [(i.name, i.status) for i in workloads.items] == [("web", "ready")]
    web = workloads.items[0]
    assert web.launchpad_managed and web.launchpad_infra_id == INFRA_ID and web.counts == {"replicas": 2, "ready": 2}
    assert web.attributes == {"namespace": NS, "images": "ghcr.io/acme/web:1.2.3", "scope": "own namespace", "app": "web"}
    cluster_wide = [a for a in workloads.access if a.region is None]
    assert len(cluster_wide) == 1 and cluster_wide[0].status == d.ACCESS_DENIED and "--discovery" in cluster_wide[0].message

    assert inventory.section(d.DATABASES).access[0].status == d.ACCESS_UNSUPPORTED

    traffic = inventory.section(d.LOAD_BALANCERS)
    assert [(i.kind, i.name) for i in traffic.items] == [("k8s:service", "web"), ("k8s:ingress", "web")]
    assert traffic.items[1].attributes == {"namespace": NS, "lb_type": "ingress", "class": "nginx", "hosts": "web.acme.example",
                                           "address": "lb.acme.example", "scope": "own namespace"}
    assert traffic.items[1].counts == {"rules": 1, "tls_hosts": 1}
    assert sum(1 for a in traffic.access if a.status == d.ACCESS_DENIED) == 2


def test_cluster_role_unlocks_nodes_namespaces_and_other_namespaces_without_duplicates():
    inventory = _discover(FakeTransport({**ROUTES_NAMESPACE, **ROUTES_CLUSTER}))
    assert not any(s.denied for s in inventory.sections)
    cluster = inventory.section(d.KUBERNETES)
    assert cluster.items[0].counts == {"nodes": 2, "nodes_ready": 1} and cluster.items[0].access == d.ITEM_ACCESS_FULL
    assert cluster.items[0].attributes == {"namespace": NS, "runtime": "containerd://1.7.22", "os": "Ubuntu 22.04"}
    namespaces = [i for i in cluster.items if i.kind == "k8s:namespace"]
    assert [(i.name, i.launchpad_managed) for i in namespaces] == [(NS, True), ("payments", False), ("kube-system", False)]
    assert namespaces[0].attributes == {"own": "true"} and namespaces[0].launchpad_infra_id == INFRA_ID

    workloads = inventory.section(d.CONTAINERS)
    assert [(i.name, i.attributes["namespace"], i.status) for i in workloads.items] == [
        ("web", NS, "ready"), ("payments-api", "payments", "ready"), ("coredns", "kube-system", "degraded")]
    traffic = inventory.section(d.LOAD_BALANCERS)
    assert [(i.name, i.attributes.get("type", i.attributes["lb_type"])) for i in traffic.items] == [
        ("web", "ClusterIP"), ("web", "ingress"), ("ingress-nginx-controller", "LoadBalancer"), ("shop-edge", "NodePort"),
        ("shop", "ingress")], "cluster-wide: only LoadBalancer and NodePort services, never every ClusterIP"
    assert traffic.items[2].attributes["address"] == "203.0.113.9"


def test_nothing_secret_looking_is_copied_and_secrets_are_never_requested():
    transport = FakeTransport({**ROUTES_NAMESPACE, **ROUTES_CLUSTER})
    flat = json.dumps(_discover(transport).to_dict())
    for marker in SECRET_MARKERS:
        assert marker not in flat, marker
    paths = [path for _m, path, _p in transport.calls]
    assert not [p for p in paths if "secret" in p or "configmap" in p or "/exec" in p or "/log" in p]
    assert all(m == "GET" for m, _p, _q in transport.calls)


def test_pages_follow_continue_tokens_and_stop_at_the_cap():
    page_one = {"items": [_deployment(f"d{i}", NS) for i in range(2)], "metadata": {"continue": "more"}}
    page_two = {"items": [_deployment(f"d{i}", NS) for i in range(2, 5)]}

    class Paged(FakeTransport):
        def request(self, method, path, params=None, body=None):
            if path == f"/apis/apps/v1/namespaces/{NS}/deployments":
                self.calls.append((method, path, dict(params or {})))
                return 200, page_two if (params or {}).get("continue") == "more" else page_one
            return super().request(method, path, params, body)

    transport = Paged(ROUTES_NAMESPACE)
    inventory = _discover(transport, scope=d.DiscoveryScope(regions=(), categories=(d.CONTAINERS,)))
    assert [i.name for i in inventory.section(d.CONTAINERS).items] == ["d0", "d1", "d2", "d3", "d4"]
    assert [q.get("continue") for _m, p, q in transport.calls if p == f"/apis/apps/v1/namespaces/{NS}/deployments"] == [None, "more"]
    capped = _discover(Paged(ROUTES_NAMESPACE), scope=d.DiscoveryScope(regions=(), categories=(d.CONTAINERS,), max_items_per_section=3))
    assert len(capped.section(d.CONTAINERS).items) == 3 and capped.section(d.CONTAINERS).truncated


def test_unreachable_cluster_and_missing_namespace_surface_as_data_or_unavailable():
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    class Down(FakeTransport):
        def request(self, method, path, params=None, body=None):
            raise ProvisioningUnavailable("Could not reach the API server")
    with pytest.raises(d.DiscoveryUnavailable, match="Could not reach"):
        _discover(Down({}))
    with pytest.raises(d.DiscoveryUnavailable):
        _discover(FakeTransport(ROUTES_NAMESPACE), infra=_infra(namespace=""))
    inventory = _discover(FakeTransport(ROUTES_NAMESPACE, status_for_unknown=500))
    assert all(a.status == d.ACCESS_ERROR for a in inventory.section(d.KUBERNETES).access if a.region is None and a.actions)
    expired = _discover(FakeTransport(ROUTES_NAMESPACE), scope=d.DiscoveryScope(regions=(), timeout_seconds=0))
    assert expired.section(d.CONTAINERS).access[0].status == d.ACCESS_TIMEOUT


def test_actions_follow_the_policy_data_and_the_adapter_exposes_the_port():
    adapter = adapter_for("byo")
    port = adapter.discovery_port()
    assert isinstance(port, byo.ByoDiscovery) and adapter.discovers()
    assert adapter.discovery_credentials(_infra()) == {}
    actions = port.required_actions()
    assert "list apps/deployments" in actions and "list core/nodes [cluster-wide]" in actions
    cluster_rules = {(r, v) for rule in policy_data.discovery_rules() for r in rule["resources"] for v in rule["verbs"]}
    assert all((a.split()[1].split("/")[1], a.split()[0]) in cluster_rules for a in actions if a.endswith("[cluster-wide]"))
    assert not [a for a in actions if "secret" in a or "configmap" in a]
    assert port.actions_for(d.DATABASES) == ()


@pytest.mark.parametrize("scope_name", ["namespace", "cluster"])
def test_demo_inventory_reflects_the_recorded_discovery_scope(scope_name):
    port = adapter_for("byo").discovery_port()
    scope = d.DiscoveryScope(regions=())
    infra = _infra(scope_name)
    first = port.demo_inventory(infra, scope)
    assert first.to_dict()["sections"] == port.demo_inventory(infra, scope).to_dict()["sections"]
    assert first.simulated and first.account_id == "prod-eu"
    cluster = first.section(d.KUBERNETES)
    if scope_name == "cluster":
        assert not any(s.denied for s in first.sections) and [i.kind for i in cluster.items][1:] == ["k8s:namespace"] * 4
        assert cluster.items[0].access == d.ITEM_ACCESS_FULL and cluster.items[0].counts["nodes"] >= 3
    else:
        assert [i.kind for i in cluster.items] == ["k8s:cluster"] and cluster.denied
        assert cluster.items[0].access == d.ITEM_ACCESS_LIMITED
        assert all("--discovery" in a.message for s in first.sections for a in s.access if a.status == d.ACCESS_DENIED)
    own = [i for s in first.sections for i in s.items if i.launchpad_managed]
    assert own and all(i.launchpad_infra_id == INFRA_ID for i in own)
    assert first.section(d.DATABASES).access[0].status == d.ACCESS_UNSUPPORTED
    assert "SUPERSECRET" not in json.dumps(first.to_dict())
