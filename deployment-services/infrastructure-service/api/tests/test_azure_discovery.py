"""Azure DiscoveryPort against stubbed ARM: normalized rows per resource type, no secret field copied,
denial and unregistered-provider outcomes as data, the resource group as the scope, deterministic demo."""
import json
import types

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers.azure import discovery as az
from api.cloud_providers.azure import policy_data
from api.cloud_providers.registry import adapter_for

SUB = "11111111-2222-3333-4444-555555555555"
TENANT = "22222222-3333-4444-5555-666666666666"
RG = "launchpad-demo"
INFRA_ID = "0193a5b2-7c41-7d3e-9f00-112233445566"
BASE = f"{az.ARM}/subscriptions/{SUB}/resourceGroups/{RG}/providers"
RID = f"/subscriptions/{SUB}/resourceGroups/{RG}/providers"
SECRET_MARKERS = ("SUPERSECRET", "adminuser", "-----BEGIN", "sshPublicKey", "secretRef")


def _infra(compute_type="container_apps"):
    return types.SimpleNamespace(id=INFRA_ID, code=SUB, region="eastus", compute_type=compute_type,
                                 provider_identity={"tenant_id": TENANT, "resource_group": RG}, is_mock=False)


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.text = json.dumps(body)
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, dict(params or {})))
        assert (headers or {}).get("Authorization") == "Bearer arm-token"
        assert params and params.get("api-version"), "every ARM call names an api-version"
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                return FakeResponse(*response) if isinstance(response, tuple) else FakeResponse(200, response)
        return FakeResponse(404, {"error": {"code": "NotFound"}})


AKS = {"value": [
    {"id": f"{RID}/Microsoft.ContainerService/managedClusters/payments-aks", "name": "payments-aks", "location": "eastus",
     "sku": {"name": "Base", "tier": "Standard"}, "tags": {"team": "payments"},
     "systemData": {"createdAt": "2024-02-01T10:00:00Z"},
     "properties": {"provisioningState": "Succeeded", "kubernetesVersion": "1.31.3", "currentKubernetesVersion": "1.31.3",
                    "powerState": {"code": "Running"},
                    "agentPoolProfiles": [{"name": "system", "count": 3}, {"name": "user", "count": 2}],
                    "linuxProfile": {"adminUsername": "adminuser", "ssh": {"publicKeys": [{"keyData": "sshPublicKey SUPERSECRET"}]}},
                    "servicePrincipalProfile": {"clientId": "msi", "secret": "SUPERSECRET"}}},
    {"id": f"{RID}/Microsoft.ContainerService/managedClusters/lp-abc-aks", "name": "lp-abc-aks", "location": "westeurope",
     "sku": {"name": "Automatic", "tier": "Standard"}, "tags": {"launchpad-infra": INFRA_ID, "launchpad-managed": "true"},
     "properties": {"provisioningState": "Succeeded", "kubernetesVersion": "1.31.3", "agentPoolProfiles": [{"name": "system", "count": 2}]}},
]}
ENVS = {"value": [{"id": f"{RID}/Microsoft.App/managedEnvironments/payments-env", "name": "payments-env", "location": "eastus",
                   "properties": {"provisioningState": "Succeeded", "defaultDomain": "abc.eastus.azurecontainerapps.io"}}]}
APPS = {"value": [
    {"id": f"{RID}/Microsoft.App/containerApps/payments-api", "name": "payments-api", "location": "eastus",
     "tags": {"launchpad-infra": INFRA_ID},
     "properties": {"provisioningState": "Succeeded", "runningStatus": "Running", "latestReadyRevisionName": "payments-api--0003",
                    "environmentId": f"{RID}/Microsoft.App/managedEnvironments/payments-env",
                    "configuration": {"ingress": {"fqdn": "payments-api.abc.eastus.azurecontainerapps.io", "external": True},
                                      "secrets": [{"name": "db", "value": "SUPERSECRET"}]},
                    "template": {"containers": [{"image": "x", "env": [{"name": "DB_PASSWORD", "secretRef": "db"}]}]}}},
]}
PG = {"value": [{"id": f"{RID}/Microsoft.DBforPostgreSQL/flexibleServers/payments-pg", "name": "payments-pg", "location": "eastus",
                 "sku": {"name": "Standard_D2ds_v4", "tier": "GeneralPurpose"},
                 "properties": {"state": "Ready", "version": "16", "administratorLogin": "adminuser",
                                "storage": {"storageSizeGB": 128}, "highAvailability": {"mode": "ZoneRedundant"}}}]}
MYSQL = {"value": []}
REDIS = {"value": [{"id": f"{RID}/Microsoft.Cache/redis/payments-cache", "name": "payments-cache", "location": "eastus",
                    "properties": {"provisioningState": "Succeeded", "redisVersion": "6.0", "sku": {"name": "Basic", "family": "C", "capacity": 1},
                                   "accessKeys": {"primaryKey": "SUPERSECRET"}}}]}
LBS = {"value": [{"id": f"{RID}/Microsoft.Network/loadBalancers/kubernetes", "name": "kubernetes", "location": "eastus",
                  "sku": {"name": "Standard"},
                  "properties": {"provisioningState": "Succeeded",
                                 "frontendIPConfigurations": [{"name": "a", "properties": {"publicIPAddress": {"id": "/x"}}}],
                                 "loadBalancingRules": [{"name": "r1"}, {"name": "r2"}]}}]}
GWS = {"value": [{"id": f"{RID}/Microsoft.Network/applicationGateways/edge", "name": "edge", "location": "eastus",
                  "properties": {"operationalState": "Running", "sku": {"tier": "WAF_v2"}, "httpListeners": [{"name": "l"}],
                                 "sslCertificates": [{"name": "c", "properties": {"data": "-----BEGIN SUPERSECRET"}}]}}]}


def _routes(**overrides):
    routes = {
        f"{BASE}/Microsoft.ContainerService/managedClusters": AKS,
        f"{BASE}/Microsoft.App/managedEnvironments": ENVS,
        f"{BASE}/Microsoft.App/containerApps": APPS,
        f"{BASE}/Microsoft.DBforPostgreSQL/flexibleServers": PG,
        f"{BASE}/Microsoft.DBforMySQL/flexibleServers": MYSQL,
        f"{BASE}/Microsoft.Cache/redis": REDIS,
        f"{BASE}/Microsoft.Network/loadBalancers": LBS,
        f"{BASE}/Microsoft.Network/applicationGateways": GWS,
    }
    routes.update(overrides)
    return routes


def _creds():
    return {"ARM_TENANT_ID": TENANT, "ARM_SUBSCRIPTION_ID": SUB, "ARM_CLIENT_ID": "app", "ARM_CLIENT_SECRET": "SUPERSECRET"}


def _port(session, token_for=None):
    return az.AzureDiscovery(adapter_for("azure"), session=session, token_for=token_for or (lambda creds, aud: "arm-token"))


def _discover(session, scope=None):
    return _port(session).discover(_infra(), _creds(), scope or d.DiscoveryScope(regions=("eastus",)))


def test_inventory_normalizes_every_resource_type_in_the_resource_group():
    session = FakeSession(_routes())
    inventory = _discover(session)
    assert inventory.provider == "azure" and inventory.account_id == SUB and not inventory.partial

    aks = inventory.section(d.KUBERNETES)
    assert aks.label == "Kubernetes clusters (AKS)"
    assert [(i.name, i.region) for i in aks.items] == [("payments-aks", "eastus"), ("lp-abc-aks", "westeurope")], \
        "the resource group is the scope: a resource in another region is still listed"
    first, own = aks.items
    assert first.kind == "microsoft.containerservice/managedclusters" and first.counts == {"nodes": 5, "node_pools": 2}
    assert first.attributes == {"mode": "standard", "tier": "Standard", "power": "Running"} and first.version == "1.31.3"
    assert first.console_url == f"https://portal.azure.com/#@/resource{RID}/Microsoft.ContainerService/managedClusters/payments-aks"
    assert own.launchpad_managed and own.launchpad_infra_id == INFRA_ID and own.attributes["mode"] == "automatic"

    apps = inventory.section(d.CONTAINERS)
    assert [(i.kind, i.name) for i in apps.items] == [("microsoft.app/managedenvironments", "payments-env"), ("microsoft.app/containerapps", "payments-api")]
    app = apps.items[1]
    assert app.version == "payments-api--0003" and app.status == "Running" and app.launchpad_managed
    assert app.attributes == {"type": "app", "fqdn": "payments-api.abc.eastus.azurecontainerapps.io", "exposure": "external", "hosted_in": "payments-env"}

    dbs = inventory.section(d.DATABASES)
    assert [(i.kind, i.name) for i in dbs.items] == [("microsoft.dbforpostgresql/flexibleservers", "payments-pg"), ("microsoft.cache/redis", "payments-cache")]
    assert dbs.items[0].attributes == {"engine": "postgres", "instance_class": "Standard_D2ds_v4", "storage_gb": "128", "availability": "ZoneRedundant"}
    assert dbs.items[1].attributes == {"engine": "redis", "tier": "Basic", "size": "C1"}
    assert len(dbs.access) == 3 and all(a.status == d.ACCESS_OK for a in dbs.access)

    lbs = inventory.section(d.LOAD_BALANCERS)
    assert [(i.name, i.attributes["lb_type"]) for i in lbs.items] == [("kubernetes", "load_balancer"), ("edge", "application_gateway")]
    assert lbs.items[0].attributes["scheme"] == "public" and lbs.items[0].counts == {"frontends": 1, "rules": 2}
    assert lbs.items[1].status == "Running" and lbs.items[1].counts == {"listeners": 1}


def test_no_secret_looking_field_reaches_the_inventory():
    flat = json.dumps(_discover(FakeSession(_routes())).to_dict())
    for marker in SECRET_MARKERS:
        assert marker not in flat, marker
    assert "DB_PASSWORD" not in flat and "linuxProfile" not in flat


def test_only_resource_group_scoped_get_calls_with_pinned_api_versions():
    session = FakeSession(_routes())
    _discover(session)
    for url, params in session.calls:
        assert url.startswith(BASE), url
        assert params["api-version"] == az.API_VERSIONS[url[len(BASE) + 1:]]
    assert not [u for u, _ in session.calls if "/subscriptions/" in u and "/resourceGroups/" not in u], "never subscription-wide"


def test_denied_and_unregistered_reads_become_access_rows():
    session = FakeSession(_routes(**{
        f"{BASE}/Microsoft.ContainerService/managedClusters": (403, {"error": {"code": "AuthorizationFailed", "message": "no"}}),
        f"{BASE}/Microsoft.Cache/redis": (400, {"error": {"code": "NoRegisteredProviderFound", "message": "No registered resource provider found for location"}}),
        f"{BASE}/Microsoft.Network/applicationGateways": (500, {"error": {"code": "InternalServerError"}}),
    }))
    inventory = _discover(session)
    assert inventory.partial
    aks = inventory.section(d.KUBERNETES)
    assert aks.items == () and aks.denied
    assert aks.access[0].actions == ("Microsoft.ContainerService/managedClusters/read",)
    dbs = inventory.section(d.DATABASES)
    assert [i.kind for i in dbs.items] == ["microsoft.dbforpostgresql/flexibleservers"]
    assert {a.status for a in dbs.access} == {d.ACCESS_OK, d.ACCESS_UNSUPPORTED}
    lbs = inventory.section(d.LOAD_BALANCERS)
    assert [i.name for i in lbs.items] == ["kubernetes"], "the load balancers still list when the gateway read fails"
    assert {a.status for a in lbs.access} == {d.ACCESS_OK, d.ACCESS_ERROR}
    assert "SUPERSECRET" not in json.dumps(inventory.to_dict())


def test_pagination_follows_next_link_until_the_cap():
    page1 = {"value": AKS["value"][:1], "nextLink": f"{BASE}/Microsoft.ContainerService/managedClusters?$skiptoken=abc"}
    session = FakeSession(_routes(**{f"{BASE}/Microsoft.ContainerService/managedClusters": page1}))

    def get(url, params=None, timeout=None, headers=None):
        session.calls.append((url, dict(params or {})))
        if "skiptoken" in url:
            return FakeResponse(200, {"value": AKS["value"][1:]})
        return FakeSession.get(session, url, params, timeout, headers)
    session.get = get
    inventory = _discover(session, d.DiscoveryScope(regions=("eastus",), categories=(d.KUBERNETES,)))
    assert [i.name for i in inventory.section(d.KUBERNETES).items] == ["payments-aks", "lp-abc-aks"]
    capped = _port(session).discover(_infra(), _creds(), d.DiscoveryScope(regions=("eastus",), categories=(d.KUBERNETES,), max_items_per_section=1))
    assert len(capped.section(d.KUBERNETES).items) == 1 and capped.section(d.KUBERNETES).truncated


def test_sign_in_failure_and_missing_scope_are_unavailable():
    from api.cloud_providers.azure.cluster_access import ClusterAccessError

    def refuse(creds, audience):
        raise ClusterAccessError("Signing in to Azure failed (HTTP 401)")
    with pytest.raises(d.DiscoveryUnavailable):
        _port(FakeSession({}), token_for=refuse).discover(_infra(), _creds(), d.DiscoveryScope(regions=("eastus",)))
    with pytest.raises(d.DiscoveryUnavailable):
        _port(FakeSession({})).discover(_infra(), {"ARM_TENANT_ID": TENANT}, d.DiscoveryScope(regions=("eastus",)))


def test_required_actions_are_the_policy_reads_and_the_adapter_exposes_the_port():
    adapter = adapter_for("azure")
    port = adapter.discovery_port()
    assert isinstance(port, az.AzureDiscovery) and adapter.discovers()
    assert set(port.required_actions()) == set(policy_data.discovery_actions())
    for action in port.required_actions():
        assert action in policy_data.actions("container_apps"), action
    assert port.actions_for(d.KUBERNETES) == ("Microsoft.ContainerService/managedClusters/read",)
    assert port.actions_for(d.CONTAINERS) == ("Microsoft.App/containerApps/read",)
    assert set(d.CORE_CATEGORIES) <= set(port.section_labels()) <= set(d.CATEGORIES)


@pytest.mark.parametrize("compute_type", ["container_apps", "aks", "azure_vm"])
def test_demo_inventory_is_deterministic_simulated_and_names_this_infrastructure(compute_type):
    port = adapter_for("azure").discovery_port()
    scope = d.DiscoveryScope(regions=("eastus",))
    first = port.demo_inventory(_infra(compute_type), scope)
    assert first.to_dict()["sections"] == port.demo_inventory(_infra(compute_type), scope).to_dict()["sections"]
    assert first.simulated and not first.partial and first.account_id == SUB
    own = [i for s in first.sections for i in s.items if i.launchpad_managed]
    assert all(i.launchpad_infra_id == INFRA_ID and RG in i.id for i in own)
    assert bool(own) == (compute_type in ("container_apps", "aks"))
    assert any(not i.launchpad_managed for s in first.sections for i in s.items)
    assert "SUPERSECRET" not in json.dumps(first.to_dict())
