"""GCP TeardownPort against a fake GCP REST surface (never a real project): inventory finds exactly
the labelled and lp-<hash> resources and never mutates, sweep deletes in dependency order with
Retryable on "in use", verify reports leftovers with cost and unchecked scopes, access removal is a
manual customer step."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.cloud_providers import rest_teardown as rt
from api.cloud_providers.gcp import federation
from api.cloud_providers.gcp.teardown import GcpTeardown
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.teardown import (
    AccessRequired,
    Retryable,
    SimulatedTeardown,
    TeardownContext,
    VerifyReport,
)
from api.cloud_providers.terraform_layout import resource_name
from api.tests.teardown_fakes import FakeCloud

pytestmark = pytest.mark.django_db

PROJECT, NUMBER, REGION = "acme-prod-123", "123456789012", "us-central1"
COMPUTE = f"https://compute.googleapis.com/compute/v1/projects/{PROJECT}"
G = f"{COMPUTE}/global"


@pytest.fixture
def infra(settings):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name="shop", cloud_provider="gcp", compute_type="gke_autopilot", max_cpu=4, max_memory=8,
        code=PROJECT, region=REGION, organization_id=uuid.uuid4(), is_cloud_authenticated=True,
        provider_identity={"project_id": PROJECT, "project_number": NUMBER, "trust_mode": "web_identity",
                           "service_account_email": f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"},
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    return infra


def _labels(infra):
    return {"launchpad-infra": str(infra.id), "launchpad-managed": "true", "managed-by": "launchpad"}


def footprint(infra):
    """The cloud as it looks after a GKE infrastructure with a database, a cache and an Ingress."""
    cloud, name, labels = FakeCloud(), resource_name(infra.id), _labels(infra)
    other = {"launchpad-infra": str(uuid.uuid4())}
    run = f"https://run.googleapis.com/v2/projects/{PROJECT}/locations/{REGION}/services"
    cloud.collection(run, "services")
    cloud.add(run, f"https://run.googleapis.com/v2/projects/{PROJECT}/locations/{REGION}/services/web",
              {"name": f"projects/{PROJECT}/locations/{REGION}/services/web", "labels": labels})
    cloud.add(run, f"https://run.googleapis.com/v2/projects/{PROJECT}/locations/{REGION}/services/theirs",
              {"name": f"projects/{PROJECT}/locations/{REGION}/services/theirs", "labels": other})
    gke = f"https://container.googleapis.com/v1/projects/{PROJECT}/locations"
    cloud.collection(f"{gke}/-/clusters", "clusters")
    cloud.add(f"{gke}/-/clusters", f"{gke}/{REGION}/clusters/{name}",
              {"name": name, "location": REGION, "resourceLabels": labels})
    sql = f"https://sqladmin.googleapis.com/v1/projects/{PROJECT}/instances"
    cloud.collection(sql, "items")
    cloud.add(sql, f"{sql}/lp-db1", {"name": "lp-db1", "region": REGION, "settings": {"userLabels": labels}})
    cloud.add(sql, f"{sql}/customer-db", {"name": "customer-db", "region": REGION, "settings": {"userLabels": {}}})
    redis = f"https://redis.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/instances"
    cloud.collection(redis, "instances")
    cloud.add(redis, f"https://redis.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/instances/lp-cache",
              {"name": f"projects/{PROJECT}/locations/{REGION}/instances/lp-cache", "labels": labels})
    ar = f"https://artifactregistry.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/repositories"
    cloud.collection(ar, "repositories")
    cloud.add(ar, f"{ar}/{name}", {"name": f"projects/{PROJECT}/locations/{REGION}/repositories/{name}", "labels": labels})
    secrets = f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}/secrets"
    cloud.collection(secrets, "secrets")
    cloud.add(secrets, f"{secrets}/lp-db1-credentials", {"name": f"projects/{PROJECT}/secrets/lp-db1-credentials",
                                                         "labels": labels})
    cloud.add(secrets, f"{secrets}/payments", {"name": f"projects/{PROJECT}/secrets/payments", "labels": {}})
    for kind in ("instances", "networkEndpointGroups", "routers", "addresses", "subnetworks", "forwardingRules"):
        cloud.collection(f"{COMPUTE}/aggregated/{kind}", kind, aggregated=True)
    for kind in ("firewalls", "networks", "addresses", "forwardingRules"):
        cloud.collection(f"{G}/{kind}", "items")
    net = f"{G}/networks/{name}-vpc"

    def compute(list_kind, url, item, scope=None, list_url=None):
        cloud.add(list_url or f"{COMPUTE}/aggregated/{list_kind}", url, {**item, "selfLink": url}, scope)

    compute("instances", f"{COMPUTE}/zones/{REGION}-b/instances/{name}-vm",
            {"name": f"{name}-vm", "zone": f"{COMPUTE}/zones/{REGION}-b", "labels": labels}, "zones/us-central1-b")
    compute("networkEndpointGroups", f"{COMPUTE}/zones/{REGION}-b/networkEndpointGroups/k8s1-neg",
            {"name": "k8s1-neg", "zone": f"{COMPUTE}/zones/{REGION}-b", "network": net}, "zones/us-central1-b")
    compute("routers", f"{COMPUTE}/regions/{REGION}/routers/{name}-router",
            {"name": f"{name}-router", "region": f"{COMPUTE}/regions/{REGION}"}, "regions/us-central1")
    compute("subnetworks", f"{COMPUTE}/regions/{REGION}/subnetworks/{name}-workloads",
            {"name": f"{name}-workloads", "region": f"{COMPUTE}/regions/{REGION}"}, "regions/us-central1")
    compute("subnetworks", f"{COMPUTE}/regions/{REGION}/subnetworks/default",
            {"name": "default", "region": f"{COMPUTE}/regions/{REGION}"}, "regions/us-central1")
    compute(None, f"{G}/firewalls/k8s-fw-abc", {"name": "k8s-fw-abc", "network": net}, list_url=f"{G}/firewalls")
    compute(None, f"{G}/firewalls/default-allow-ssh", {"name": "default-allow-ssh", "network": f"{G}/networks/default"},
            list_url=f"{G}/firewalls")
    compute(None, net, {"name": f"{name}-vpc", "peerings": [{"name": "servicenetworking-googleapis-com"}]},
            list_url=f"{G}/networks")
    compute(None, f"{G}/addresses/{name}-ingress", {"name": f"{name}-ingress", "address": "34.1.2.3"},
            list_url=f"{G}/addresses")
    compute(None, f"{G}/addresses/{name}-private-services", {"name": f"{name}-private-services"},
            list_url=f"{G}/addresses")
    compute(None, f"{G}/forwardingRules/k8s2-fr", {"name": "k8s2-fr", "IPAddress": "34.1.2.3",
                                                   "target": f"{G}/targetHttpProxies/k8s2-tp"},
            list_url=f"{G}/forwardingRules")
    cloud.add(None, f"{G}/targetHttpProxies/k8s2-tp", {"urlMap": f"{G}/urlMaps/k8s2-um"})
    cloud.add(None, f"{G}/urlMaps/k8s2-um", {"defaultService": f"{G}/backendServices/k8s2-bs",
                                             "pathMatchers": [{"pathRules": [{"service": f"{G}/backendServices/k8s2-bs2"}]}]})
    cloud.add(None, f"{G}/backendServices/k8s2-bs", {"healthChecks": [f"{G}/healthChecks/k8s2-hc"]})
    cloud.add(None, f"{G}/backendServices/k8s2-bs2", {"healthChecks": [f"{G}/healthChecks/k8s2-hc"]})
    cloud.add(None, f"{G}/healthChecks/k8s2-hc", {})
    cloud.posts[f"{net}/removePeering"] = lambda body: (cloud.items[net].update(peerings=[]),
                                                       SimpleNamespace(status_code=200, content=b"{}", text="{}",
                                                                       json=dict))[1]
    bucket = ADAPTERS["gcp"].terraform_identity(infra)["state_bucket"]
    objects = f"https://storage.googleapis.com/storage/v1/b/{bucket}/o"
    cloud.collection(objects, "items")
    cloud.add(objects, f"{objects}/infra%2F{infra.id}%2Fdefault.tfstate?generation=7",
              {"name": f"infra/{infra.id}/default.tfstate", "generation": "7"})
    return cloud


def _port(infra, cloud):
    port = ADAPTERS["gcp"].teardown(infra)
    port._session = cloud
    return port


@pytest.fixture(autouse=True)
def _token():
    with patch.object(type(ADAPTERS["gcp"]), "_deployer_token", lambda *_a: SimpleNamespace(token="tok")), \
            patch.object(type(ADAPTERS["gcp"]), "teardown_is_simulated", staticmethod(lambda infra: infra.is_mock)):
        yield


def _kinds(resources):
    return [(r.kind, r.name) for r in resources]


def test_the_adapter_returns_the_real_port_only_for_a_real_provider(infra, settings):
    assert isinstance(ADAPTERS["gcp"].teardown(infra), GcpTeardown)
    infra.is_mock = True
    assert isinstance(ADAPTERS["gcp"].teardown(infra), SimulatedTeardown)
    infra.is_mock = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    assert not isinstance(ADAPTERS["gcp"].teardown(infra), GcpTeardown)


def test_inventory_is_complete_exact_and_read_only(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    resources = _port(infra, cloud).inventory(TeardownContext(infra=infra))
    found = _kinds(resources)
    for expected in [("gcp:run.service", "web"), ("gcp:container.cluster", name), ("gcp:compute.instance", f"{name}-vm"),
                     ("gcp:sql.instance", "lp-db1"), ("gcp:redis.instance", "lp-cache"),
                     ("gcp:artifactregistry.repository", name), ("gcp:secretmanager.secret", "lp-db1-credentials"),
                     ("gcp:compute.forwardingRule", "k8s2-fr"), ("gcp:compute.targetHttpProxy", "k8s2-tp"),
                     ("gcp:compute.urlMap", "k8s2-um"), ("gcp:compute.backendService", "k8s2-bs"),
                     ("gcp:compute.backendService", "k8s2-bs2"), ("gcp:compute.healthCheck", "k8s2-hc"),
                     ("gcp:compute.networkEndpointGroup", "k8s1-neg"), ("gcp:compute.firewall", "k8s-fw-abc"),
                     ("gcp:compute.peering", "servicenetworking-googleapis-com"), ("gcp:compute.router", f"{name}-router"),
                     ("gcp:compute.globalAddress", f"{name}-ingress"), ("gcp:compute.subnetwork", f"{name}-workloads"),
                     ("gcp:compute.network", f"{name}-vpc"), ("gcp:iam.workloadIdentityPool", "launchpad")]:
        assert expected in found, expected
    assert found.count(("gcp:compute.healthCheck", "k8s2-hc")) == 1
    for stranger in ("theirs", "customer-db", "payments", "default", "default-allow-ssh"):
        assert stranger not in [n for _k, n in found]
    assert any(r.kind == "gcp:storage.objects" and r.name.endswith("default.tfstate#7") for r in resources)
    assert cloud.mutations() == []
    cluster = next(r for r in resources if r.kind == "gcp:container.cluster")
    assert cluster.billable and cluster.usd_per_day == 2.40 and cluster.owner == "terraform"
    assert all(r.status == "manual" and not r.billable for r in resources if r.owner == "access")


def test_sweep_deletes_in_dependency_order_then_verify_is_clean(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    emitted = []
    ctx.emit = emitted.append
    outcomes = port.sweep(ctx)
    assert all(r.status == "deleted" for r in outcomes)
    assert [r.name for r in emitted] == [r.name for r in outcomes]
    order = [u.split("?")[0].rsplit("/", 1)[-1] for m, u in cloud.mutations() if m in ("DELETE", "POST")]

    def before(a, b):
        assert order.index(a) < order.index(b), (a, b, order)

    before("web", name)
    before("k8s2-fr", "k8s2-tp")
    before("k8s2-tp", "k8s2-um")
    before("k8s2-um", "k8s2-bs")
    before("k8s2-bs", "k8s2-hc")
    before("removePeering", f"{name}-private-services")
    before(f"{name}-workloads", f"{name}-vpc")
    sql = [m for m, u in cloud.mutations() if u.endswith("/instances/lp-db1")]
    assert sql == ["PATCH", "DELETE"]
    report = port.verify(ctx)
    assert report.ok, report.to_dict()
    assert {"gke", "sql", "compute.loadBalancers", "storage.state"} <= set(report.checked_scopes)
    assert f"{G}/firewalls/default-allow-ssh" in cloud.items
    assert f"https://sqladmin.googleapis.com/v1/projects/{PROJECT}/instances/customer-db" in cloud.items


def test_a_subnet_still_in_use_raises_retryable_and_the_next_sweep_finishes(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    subnet = f"{COMPUTE}/regions/{REGION}/subnetworks/{name}-workloads"
    cloud.in_use[subnet] = 1
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    with pytest.raises(Retryable) as e:
        port.sweep(ctx)
    assert f"{name}-workloads" in str(e.value) and e.value.retry_after > 0
    port.sweep(ctx)
    assert cloud.gone(subnet) and cloud.gone(f"{G}/networks/{name}-vpc")
    assert port.verify(ctx).ok


def test_a_denied_delete_asks_for_a_policy_refresh(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    cloud.deny.add(("DELETE", f"https://container.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/clusters/{name}"))
    with pytest.raises(AccessRequired):
        _port(infra, cloud).sweep(TeardownContext(infra=infra))


def test_verify_prices_leftovers_and_never_claims_clean_over_an_unreadable_scope(infra):
    cloud = footprint(infra)
    report = _port(infra, cloud).verify(TeardownContext(infra=infra))
    assert not report.ok
    assert report.usd_per_day_total == pytest.approx(2.40 + 0.40 + 0.25 + 1.18 + 0.01 + 0.002 + 0.60 + 0.24 + 0.24 + 0.01, abs=0.01)
    assert all(r.manual_commands for r in report.leftovers)
    assert cloud.mutations() == []

    empty = FakeCloud()
    for url, key in footprint(infra).lists.items():
        empty.collection(url, key["key"], key["aggregated"])
    empty.list_status[f"https://sqladmin.googleapis.com/v1/projects/{PROJECT}/instances"] = (403, "PERMISSION_DENIED")
    empty.list_status[f"https://redis.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/instances"] = (
        403, "SERVICE_DISABLED: Redis API has not been used in project 123456789012")
    report = _port(infra, empty).verify(TeardownContext(infra=infra))
    assert not report.leftovers and not report.ok
    assert [s.split(":")[0] for s in report.unchecked_scopes] == ["sql"]
    assert "redis" in report.checked_scopes
    roundtrip = VerifyReport.from_dict(report.to_dict())
    assert roundtrip.unchecked_scopes == report.unchecked_scopes


def test_destroy_removes_runtime_services_first_and_reports_a_failed_terraform_without_raising(infra):
    from api.models.environment import Environment

    cloud = footprint(infra)
    calls = []

    def fake_destroy(_infra):
        calls.append(cloud.gone(f"https://run.googleapis.com/v2/projects/{PROJECT}/locations/{REGION}/services/web"))
        Environment.objects.filter(infrastructure=infra).update(status="ERROR", error_message="Destroy failed: in use")

    with patch.object(type(ADAPTERS["gcp"]), "provisioner_for", lambda *_a: SimpleNamespace(destroy=fake_destroy)):
        outcomes = _port(infra, cloud).destroy(TeardownContext(infra=infra))
    assert calls == [True]
    tf = outcomes[-1]
    assert tf.kind == "gcp:terraform.destroy" and tf.status == "present" and "in use" in tf.reason


def test_revoke_access_is_manual_and_keeps_shared_objects_for_siblings(infra):
    federation.CACHE._tokens[(str(infra.id), NUMBER, "x")] = SimpleNamespace(token="t", expires_at=1e12)
    federation.CACHE._tokens[("other", NUMBER, "x")] = SimpleNamespace(token="t", expires_at=1e12)
    port = _port(infra, footprint(infra))
    alone = port.revoke_access(TeardownContext(infra=infra))
    assert {r.kind for r in alone} >= {"gcp:iam.workloadIdentityPoolProvider", "gcp:iam.impersonationBinding",
                                       "gcp:iam.workloadIdentityPool", "gcp:iam.serviceAccount", "gcp:iam.customRole",
                                       "gcp:storage.bucket"}
    assert all(r.status == "manual" and r.owner == "access" and not r.billable for r in alone)
    assert all(r.manual_commands[0].startswith(f"LAUNCHPAD_INFRA_ID={infra.id} LAUNCHPAD_GCP_PROJECT_ID={PROJECT}")
               and "delete_gcp_launchpad.sh" in r.manual_commands[0] for r in alone)
    assert (str(infra.id), NUMBER, "x") not in federation.CACHE._tokens
    assert ("other", NUMBER, "x") in federation.CACHE._tokens
    shared = port.revoke_access(TeardownContext(infra=infra, scope_siblings=[str(uuid.uuid4())]))
    assert {r.kind for r in shared} == {"gcp:iam.workloadIdentityPoolProvider", "gcp:iam.impersonationBinding"}
    federation.CACHE.clear()


def test_cost_table_and_rest_outcomes():
    table = rt.costs(str(__import__("pathlib").Path(rt.__file__).parent / "gcp"))
    assert table["per_day"]["container.cluster"] == 2.40
    assert set(table["billable"]) <= set(table["per_day"])
    assert all(table["per_day"][k] > 0 for k in table["billable"])


def test_pages_are_followed(infra):
    cloud = footprint(infra)
    cloud.page_size = 1
    names = {r.name for r in _port(infra, cloud).inventory(TeardownContext(infra=infra))}
    assert {"lp-db1-credentials", "web", "lp-db1"} <= names
    assert any(p.get("pageToken") for _m, _u, p, _b in cloud.requests)


def test_a_load_balancer_chain_left_by_an_async_rule_delete_is_still_found(infra):
    cloud = footprint(infra)
    proxy = f"{G}/targetHttpProxies/k8s2-tp"
    cloud.in_use[proxy] = 1
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    with pytest.raises(Retryable):
        port.sweep(ctx)
    assert cloud.gone(f"{G}/forwardingRules/k8s2-fr") and not cloud.gone(proxy)
    assert "compute.targetHttpProxy" in {r.kind.split(":")[1] for r in port.verify(ctx).leftovers}
    port.sweep(ctx)
    assert cloud.gone(proxy) and cloud.gone(f"{G}/healthChecks/k8s2-hc")
    assert port.verify(ctx).ok


def test_the_state_stays_while_something_it_describes_could_not_be_deleted(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    cluster = f"https://container.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/clusters/{name}"
    cloud.statuses[("DELETE", cluster)] = [(400, '{"error": {"message": "invalid argument"}}')]
    outcomes = _port(infra, cloud).sweep(TeardownContext(infra=infra))
    assert next(r for r in outcomes if r.name == name).status == "present"
    assert not any(r.kind == "gcp:storage.objects" for r in outcomes)
    assert any("default.tfstate" in u for u in cloud.items)


def test_transient_errors_retry_instead_of_ending_the_step(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    cluster = f"https://container.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/clusters/{name}"
    cloud.statuses[("DELETE", cluster)] = [(503, "backend unavailable")]
    with pytest.raises(Retryable):
        _port(infra, cloud).sweep(TeardownContext(infra=infra))


def test_only_a_structured_api_off_reason_counts_as_checked(infra):
    empty = FakeCloud()
    for url, spec in footprint(infra).lists.items():
        empty.collection(url, spec["key"], spec["aggregated"])
    empty.list_status[f"https://sqladmin.googleapis.com/v1/projects/{PROJECT}/instances"] = (
        403, "The caller's service account is disabled")
    report = _port(infra, empty).verify(TeardownContext(infra=infra))
    assert not report.ok and [s.split(":")[0] for s in report.unchecked_scopes] == ["sql"]


def test_peerings_of_one_network_have_distinct_ids(infra):
    cloud, name = footprint(infra), resource_name(infra.id)
    cloud.items[f"{G}/networks/{name}-vpc"]["peerings"].append({"name": "other-peering"})
    peerings = [r for r in _port(infra, cloud).inventory(TeardownContext(infra=infra)) if r.kind == "gcp:compute.peering"]
    assert len({r.id for r in peerings}) == 2
