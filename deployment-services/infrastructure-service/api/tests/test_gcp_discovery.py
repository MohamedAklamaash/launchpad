"""GCP DiscoveryPort against stubbed Google APIs: normalized rows, no secret field copied, denial and
disabled-API outcomes as data, the scope's regions, cap and deadline respected, deterministic demo."""
import json
import types

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers.gcp import discovery as gcp_discovery
from api.cloud_providers.gcp import policy_data
from api.cloud_providers.registry import adapter_for

PROJECT = "acme-prod"
INFRA_ID = "0193a5b2-7c41-7d3e-9f00-112233445566"
SECRET_MARKERS = ("SUPERSECRET", "-----BEGIN", "DB_PASSWORD", "authString", "masterAuth")


def _infra(compute_type="cloud_run", region="us-central1"):
    return types.SimpleNamespace(id=INFRA_ID, code=PROJECT, region=region, compute_type=compute_type,
                                 provider_identity={"project_id": PROJECT}, is_mock=False)


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.content = json.dumps(body).encode()
        self.text = json.dumps(body)

    def json(self):
        return json.loads(self.text)


class FakeSession:
    """Routes GET urls to canned bodies; records every call so the test can assert read-only GETs."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, dict(params or {}), headers or {}))
        assert "Bearer tok-deployer" == (headers or {}).get("Authorization")
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                return FakeResponse(*response) if isinstance(response, tuple) else FakeResponse(200, response)
        return FakeResponse(404, {"error": {"message": "not found"}})


GKE = {"clusters": [
    {"name": "payments-gke", "location": "us-central1-a", "status": "RUNNING", "currentMasterVersion": "1.31.4-gke.1",
     "currentNodeCount": 4, "nodePools": [{"name": "default"}, {"name": "spot"}], "createTime": "2024-02-01T10:00:00Z",
     "masterAuth": {"clusterCaCertificate": "-----BEGIN CERTIFICATE----- SUPERSECRET", "clientKey": "SUPERSECRET"},
     "resourceLabels": {"team": "payments"}},
    {"name": "lp-abc123-gke", "location": "us-central1", "status": "RUNNING", "currentMasterVersion": "1.31.4-gke.1",
     "currentNodeCount": 2, "autopilot": {"enabled": True}, "resourceLabels": {"launchpad-infra": INFRA_ID, "managed-by": "launchpad"}},
    {"name": "far-away", "location": "europe-west1-b", "status": "RUNNING", "currentNodeCount": 9},
]}
RUN = {"services": [
    {"name": f"projects/{PROJECT}/locations/us-central1/services/search-api", "uri": "https://search-api-x-uc.a.run.app",
     "ingress": "INGRESS_TRAFFIC_ALL", "createTime": "2024-06-01T00:00:00Z",
     "latestReadyRevision": f"projects/{PROJECT}/locations/us-central1/services/search-api/revisions/search-api-00007-abc",
     "terminalCondition": {"state": "CONDITION_SUCCEEDED"},
     "template": {"containers": [{"image": "gcr.io/x/y", "env": [{"name": "DB_PASSWORD", "value": "SUPERSECRET"}]}]},
     "labels": {"launchpad-infra": INFRA_ID}},
]}
SQL = {"items": [
    {"name": "payments-pg", "region": "us-central1", "state": "RUNNABLE", "databaseVersion": "POSTGRES_16",
     "createTime": "2023-03-21T11:05:00Z", "settings": {"tier": "db-custom-2-7680", "availabilityType": "REGIONAL",
                                                        "userLabels": {"env": "prod"}, "databaseFlags": [{"name": "x", "value": "SUPERSECRET"}]},
     "serverCaCert": {"cert": "-----BEGIN CERTIFICATE----- SUPERSECRET"}},
    {"name": "elsewhere", "region": "asia-south1", "state": "RUNNABLE", "databaseVersion": "MYSQL_8_0"},
]}
REDIS = {"instances": [
    {"name": f"projects/{PROJECT}/locations/us-central1/instances/cache", "state": "READY", "redisVersion": "REDIS_7_0",
     "tier": "BASIC", "memorySizeGb": 1, "authString": "SUPERSECRET", "labels": {}},
]}
FWD_REGIONAL = {"items": [
    {"name": "payments-ilb", "loadBalancingScheme": "INTERNAL", "IPAddress": "10.0.0.5", "IPProtocol": "TCP",
     "backendService": f"https://www.googleapis.com/compute/v1/projects/{PROJECT}/regions/us-central1/backendServices/payments-be",
     "creationTimestamp": "2024-01-01T00:00:00.000-08:00", "selfLink": f"https://www.googleapis.com/compute/v1/projects/{PROJECT}/regions/us-central1/forwardingRules/payments-ilb"},
]}
FWD_GLOBAL = {"items": [
    {"name": "lp-abc123-https", "loadBalancingScheme": "EXTERNAL_MANAGED", "IPAddress": "34.1.2.3", "IPProtocol": "TCP",
     "target": f"https://www.googleapis.com/compute/v1/projects/{PROJECT}/global/targetHttpsProxies/lp-abc123-proxy",
     "labels": {"launchpad-infra": INFRA_ID}},
]}


def _routes(**overrides):
    routes = {
        f"{gcp_discovery.CONTAINER}/projects/{PROJECT}/locations/-/clusters": GKE,
        f"{gcp_discovery.RUN}/projects/{PROJECT}/locations/us-central1/services": RUN,
        f"{gcp_discovery.SQL}/projects/{PROJECT}/instances": SQL,
        f"{gcp_discovery.REDIS}/projects/{PROJECT}/locations/us-central1/instances": REDIS,
        f"{gcp_discovery.COMPUTE}/projects/{PROJECT}/regions/us-central1/forwardingRules": FWD_REGIONAL,
        f"{gcp_discovery.COMPUTE}/projects/{PROJECT}/global/forwardingRules": FWD_GLOBAL,
    }
    routes.update(overrides)
    return routes


def _port(session):
    return gcp_discovery.GcpDiscovery(adapter_for("gcp"), session=session)


def _discover(session, scope=None):
    scope = scope or d.DiscoveryScope(regions=("us-central1",))
    return _port(session).discover(_infra(), {"GOOGLE_OAUTH_ACCESS_TOKEN": "tok-deployer"}, scope)


def test_inventory_normalizes_every_section_and_marks_launchpad_rows():
    session = FakeSession(_routes())
    inventory = _discover(session)
    assert inventory.provider == "gcp" and inventory.account_id == PROJECT and not inventory.partial
    assert inventory.regions_scanned == ("us-central1",)

    gke = inventory.section(d.KUBERNETES)
    assert gke.label == "Kubernetes clusters (GKE)"
    assert [i.name for i in gke.items] == ["payments-gke", "lp-abc123-gke"], "clusters outside the scope's regions are filtered"
    first, own = gke.items
    assert first.kind == "container.cluster" and first.region == "us-central1" and first.counts == {"nodes": 4, "node_pools": 2}
    assert first.attributes == {"mode": "standard", "location": "us-central1-a"} and first.version == "1.31.4-gke.1"
    assert first.console_url.startswith("https://console.cloud.google.com/kubernetes/clusters/details/us-central1-a/payments-gke")
    assert not first.launchpad_managed
    assert own.launchpad_managed and own.launchpad_infra_id == INFRA_ID and own.attributes["mode"] == "autopilot"

    run = inventory.section(d.CONTAINERS)
    assert [i.name for i in run.items] == ["search-api"]
    assert run.items[0].kind == "run.service" and run.items[0].version == "search-api-00007-abc"
    assert run.items[0].status == "CONDITION_SUCCEEDED" and run.items[0].attributes["url"] == "https://search-api-x-uc.a.run.app"
    assert run.items[0].launchpad_managed

    dbs = inventory.section(d.DATABASES)
    assert [(i.kind, i.name) for i in dbs.items] == [("sql.instance", "payments-pg"), ("redis.instance", "cache")]
    assert dbs.items[0].attributes == {"engine": "postgres", "instance_class": "db-custom-2-7680", "availability": "REGIONAL"}
    assert dbs.items[1].attributes == {"engine": "redis", "tier": "BASIC", "memory_gb": "1"}

    lbs = inventory.section(d.LOAD_BALANCERS)
    assert [(i.name, i.region) for i in lbs.items] == [("payments-ilb", "us-central1"), ("lp-abc123-https", "global")]
    assert lbs.items[0].attributes["target"] == "payments-be" and lbs.items[1].launchpad_managed


def test_no_secret_looking_field_reaches_the_inventory():
    inventory = _discover(FakeSession(_routes()))
    flat = json.dumps(inventory.to_dict())
    for marker in SECRET_MARKERS:
        assert marker not in flat, marker
    assert "env" not in flat.lower().replace("environment", "")  # no container env anywhere


def test_only_get_requests_with_the_deployer_token_and_only_scoped_regions():
    session = FakeSession(_routes())
    _discover(session)
    urls = [url for url, _params, _headers in session.calls]
    assert all(not url.endswith(("/delete", ":setIamPolicy")) for url in urls)
    assert not [u for u in urls if "europe-west1" in u or "asia-south1" in u], "never scans regions outside the scope"
    assert f"{gcp_discovery.RUN}/projects/{PROJECT}/locations/us-central1/services" in urls


def test_denied_and_disabled_reads_become_access_rows_not_errors():
    session = FakeSession(_routes(**{
        f"{gcp_discovery.CONTAINER}/projects/{PROJECT}/locations/-/clusters": (403, {"error": {"message": "caller lacks container.clusters.list"}}),
        f"{gcp_discovery.REDIS}/projects/{PROJECT}/locations/us-central1/instances": (403, {"error": {"status": "PERMISSION_DENIED",
                                                                                                        "message": "Cloud Memorystore for Redis API has not been used in project 1 before or it is disabled"}}),
    }))
    inventory = _discover(session)
    assert inventory.partial
    gke = inventory.section(d.KUBERNETES)
    assert gke.items == () and gke.denied
    denied = gke.access[0]
    assert denied.status == d.ACCESS_DENIED
    assert denied.actions == ("container.googleapis.com/projects.locations.clusters.list",)
    dbs = inventory.section(d.DATABASES)
    assert [i.kind for i in dbs.items] == ["sql.instance"], "Cloud SQL still fills when Memorystore is off"
    statuses = {(a.status, a.region) for a in dbs.access}
    assert (d.ACCESS_OK, None) in statuses and (d.ACCESS_UNSUPPORTED, "us-central1") in statuses
    assert not inventory.section(d.CONTAINERS).denied


def test_item_cap_truncates_and_deadline_turns_into_timeout_rows():
    many = {"clusters": [{"name": f"c{i}", "location": "us-central1", "status": "RUNNING"} for i in range(5)]}
    session = FakeSession(_routes(**{f"{gcp_discovery.CONTAINER}/projects/{PROJECT}/locations/-/clusters": many}))
    inventory = _discover(session, d.DiscoveryScope(regions=("us-central1",), max_items_per_section=2))
    gke = inventory.section(d.KUBERNETES)
    assert len(gke.items) == 2 and gke.truncated and inventory.partial

    expired = d.DiscoveryScope(regions=("us-central1",), timeout_seconds=0)
    inventory = _discover(FakeSession(_routes()), expired)
    assert all(a.status == d.ACCESS_TIMEOUT for s in inventory.sections for a in s.access)
    assert inventory.summary() == dict.fromkeys(d.CATEGORIES, 0)


def test_categories_narrow_the_run():
    session = FakeSession(_routes())
    inventory = _discover(session, d.DiscoveryScope(regions=("us-central1",), categories=(d.DATABASES,)))
    assert [s.category for s in inventory.sections] == [d.DATABASES]
    assert all(gcp_discovery.CONTAINER not in url and gcp_discovery.RUN not in url for url, _p, _h in session.calls)


def test_missing_token_is_unavailable_not_a_crash():
    with pytest.raises(d.DiscoveryUnavailable):
        _port(FakeSession({})).discover(_infra(), {}, d.DiscoveryScope(regions=("us-central1",)))


def test_required_actions_match_the_policy_reads_and_the_adapter_exposes_the_port():
    adapter = adapter_for("gcp")
    port = adapter.discovery_port()
    assert isinstance(port, gcp_discovery.GcpDiscovery) and adapter.discovers()
    declared = {f"{r['api']}/{c}" for r in policy_data.discovery()["reads"] for c in r["calls"]}
    assert set(port.required_actions()) == declared
    assert set(port.actions_for(d.KUBERNETES)) == {"container.googleapis.com/projects.locations.clusters.list"}
    assert set(port.actions_for(d.DATABASES)) == {"sqladmin.googleapis.com/instances.list", "redis.googleapis.com/projects.locations.instances.list"}
    assert set(d.CORE_CATEGORIES) <= set(port.section_labels()) <= set(d.CATEGORIES)


@pytest.mark.parametrize("compute_type", ["cloud_run", "gke_autopilot", "gce"])
def test_demo_inventory_is_deterministic_simulated_and_names_this_infrastructure(compute_type):
    port = adapter_for("gcp").discovery_port()
    scope = d.DiscoveryScope(regions=("us-central1",))
    first = port.demo_inventory(_infra(compute_type), scope)
    second = port.demo_inventory(_infra(compute_type), scope)
    assert first.to_dict()["sections"] == second.to_dict()["sections"]
    assert first.simulated and not first.partial and first.account_id == PROJECT
    assert [s.category for s in first.sections] == list(d.CATEGORIES)
    own = [i for s in first.sections for i in s.items if i.launchpad_managed]
    assert all(i.launchpad_infra_id == INFRA_ID for i in own)
    assert bool(own) == (compute_type in ("cloud_run", "gke_autopilot")), "only a provisioned compute shows Launchpad's own rows"
    assert any(not i.launchpad_managed for s in first.sections for i in s.items), "pre-existing rows too"
    other = port.demo_inventory(types.SimpleNamespace(id="0193a5b2-7c41-7d3e-9f00-ffffffffffff", code=PROJECT, region="us-central1",
                                                      compute_type=compute_type), scope)
    assert other.to_dict()["sections"] != first.to_dict()["sections"], "derived from the infrastructure id"
    flat = json.dumps(first.to_dict())
    for marker in SECRET_MARKERS:
        assert marker not in flat
