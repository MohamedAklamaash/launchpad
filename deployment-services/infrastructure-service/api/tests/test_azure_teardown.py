"""Azure TeardownPort against a fake ARM (never a real subscription): inside the resource group it
deletes exactly the tagged resources plus the untagged state account, in dependency order; the Key
Vault it leaves soft-deleted is retained (free, not blocking); an AKS node group that outlives its
cluster blocks as a manual step; Launchpad's own access is a manual customer step."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.cloud_providers.azure.teardown import AzureTeardown
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.teardown import (
    AccessRequired,
    Retryable,
    SimulatedTeardown,
    TeardownContext,
)
from api.cloud_providers.terraform_layout import resource_name
from api.tests.teardown_fakes import FakeCloud

pytestmark = pytest.mark.django_db

SUB = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
RG = "launchpad-acme"
ARM = "https://management.azure.com"
GROUP = f"/subscriptions/{SUB}/resourceGroups/{RG}"


@pytest.fixture
def infra(settings):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name="shop", cloud_provider="azure", compute_type="aks", max_cpu=4, max_memory=8, code=SUB,
        region="westeurope", organization_id=uuid.uuid4(), is_cloud_authenticated=True,
        provider_identity={"tenant_id": TENANT, "subscription_id": SUB, "client_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                           "resource_group": RG, "trust_mode": "web_identity"},
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    return infra


@pytest.fixture(autouse=True)
def _token():
    with patch.object(type(ADAPTERS["azure"]), "runtime_token", lambda *_a: "tok"), \
            patch.object(type(ADAPTERS["azure"]), "teardown_is_simulated", staticmethod(lambda infra: infra.is_mock)):
        yield


def footprint(infra):
    cloud, name = FakeCloud(), resource_name(infra.id)
    tags = {"launchpad-infra": str(infra.id), "launchpad-managed": "true"}
    cloud.collection(f"{ARM}{GROUP}/resources", "value")

    def res(provider_type, rname, tagged=True, **extra):
        rid = f"{GROUP}/providers/{provider_type}/{rname}"
        item = {"id": rid, "type": provider_type, "name": rname, "location": "westeurope",
                "tags": tags if tagged else {"owner": "customer"}, **extra}
        return cloud.add(f"{ARM}{GROUP}/resources", f"{ARM}{rid}", item)

    res("Microsoft.Network/virtualNetworks", f"{name}-vnet")
    res("Microsoft.Network/publicIPAddresses", f"{name}-ip")
    res("Microsoft.ContainerService/managedClusters", name, properties={"nodeResourceGroup": f"MC_{RG}_{name}_westeurope"})
    res("Microsoft.App/containerApps", "web")
    res("Microsoft.DBforPostgreSQL/flexibleServers", "lp-db1")
    res("Microsoft.KeyVault/vaults", f"{name}-kv")
    res("Microsoft.OperationalInsights/workspaces", f"{name}-logs")
    res("Microsoft.Storage/storageAccounts", "customerdata", tagged=False)
    state = ADAPTERS["azure"].terraform_identity(infra)["state_account"]
    state_id = f"{GROUP}/providers/Microsoft.Storage/storageAccounts/{state}"
    cloud.add(None, f"{ARM}{state_id}", {"id": state_id, "type": "Microsoft.Storage/storageAccounts", "name": state,
                                        "location": "westeurope"})
    node_group = f"{ARM}/subscriptions/{SUB}/resourceGroups/MC_{RG}_{name}_westeurope"
    cloud.add(None, node_group, {"name": f"MC_{RG}_{name}_westeurope"})
    return cloud, state, node_group


def _port(infra, cloud):
    port = ADAPTERS["azure"].teardown(infra)
    port._session = cloud
    return port


def test_the_adapter_returns_the_real_port_only_for_a_real_provider(infra):
    assert isinstance(ADAPTERS["azure"].teardown(infra), AzureTeardown)
    infra.is_mock = True
    assert isinstance(ADAPTERS["azure"].teardown(infra), SimulatedTeardown)


def test_inventory_lists_the_tagged_resources_and_the_state_account_and_never_mutates(infra):
    cloud, state, _ = footprint(infra)
    resources = _port(infra, cloud).inventory(TeardownContext(infra=infra))
    names = [r.name for r in resources if r.owner != "access"]
    assert state in names and "customerdata" not in names
    assert names.index("web") < names.index(resource_name(infra.id)) < names.index(f"{resource_name(infra.id)}-vnet")
    assert names.index("lp-db1") < names.index(f"{resource_name(infra.id)}-vnet")
    ip = next(r for r in resources if r.kind == "azure:Microsoft.Network/publicIPAddresses")
    assert ip.billable and ip.usd_per_day == 0.12
    access = [r for r in resources if r.owner == "access"]
    assert {r.kind for r in access} >= {"azure:Microsoft.Authorization/roleAssignments",
                                        "azure:Microsoft.Authorization/roleDefinitions", "azure:Microsoft.Graph/applications"}
    assert all(r.status == "manual" and "delete_azure_launchpad.sh" in r.manual_commands[0] for r in access)
    assert cloud.mutations() == []


def test_sweep_deletes_in_order_keeps_the_vault_retained_and_blocks_on_a_live_node_group(infra):
    cloud, state, node_group = footprint(infra)
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    port.sweep(ctx)
    deleted = [u.split("/")[-1] for m, u in cloud.mutations() if m == "DELETE"]
    assert deleted.index("web") < deleted.index(resource_name(infra.id)) < deleted.index(f"{resource_name(infra.id)}-vnet")
    assert deleted[-1] == state
    workspace = next(p for m, u, p, _b in cloud.requests if m == "DELETE" and u.endswith("-logs"))
    assert workspace["force"] == "true"
    assert "customerdata" not in deleted

    report = port.verify(ctx)
    assert not report.ok
    blocking = report.blocking
    assert [r.kind for r in blocking] == ["azure:Microsoft.Resources/resourceGroups"]
    assert "az group delete --name MC_" in blocking[0].manual_commands[1]
    vault = next(r for r in report.leftovers if r.kind == "azure:Microsoft.KeyVault/deletedVaults")
    assert vault.status == "retained" and not vault.billable and "az keyvault purge" in vault.manual_commands[1]

    del cloud.items[node_group]
    report = port.verify(ctx)
    assert report.ok, report.to_dict()
    assert any(r.status == "retained" for r in report.leftovers)


def test_a_resource_still_in_use_is_retried(infra):
    cloud, _state, _ = footprint(infra)
    vnet = f"{ARM}{GROUP}/providers/Microsoft.Network/virtualNetworks/{resource_name(infra.id)}-vnet"
    cloud.in_use[vnet] = 1
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    with pytest.raises(Retryable):
        port.sweep(ctx)
    port.sweep(ctx)
    assert cloud.gone(vnet)


def test_a_denied_delete_asks_for_a_policy_refresh(infra):
    cloud, _state, _ = footprint(infra)
    cloud.deny.add(("DELETE", "*"))
    with pytest.raises(AccessRequired):
        _port(infra, cloud).sweep(TeardownContext(infra=infra))


def test_an_unreadable_group_is_never_clean(infra):
    cloud, _state, _ = footprint(infra)
    cloud.list_status[f"{ARM}{GROUP}/resources"] = (403, "AuthorizationFailed")
    report = _port(infra, cloud).verify(TeardownContext(infra=infra))
    assert not report.ok and report.unchecked_scopes


def test_destroy_deletes_runtime_apps_first_then_terraform(infra):
    from api.models.environment import Environment

    cloud, _state, _ = footprint(infra)
    seen = []

    def fake_destroy(_infra):
        seen.append(cloud.gone(f"{ARM}{GROUP}/providers/Microsoft.App/containerApps/web"))
        Environment.objects.filter(infrastructure=infra).update(status="DESTROYED")

    with patch.object(type(ADAPTERS["azure"]), "provisioner_for", lambda *_a: SimpleNamespace(destroy=fake_destroy)):
        outcomes = _port(infra, cloud).destroy(TeardownContext(infra=infra))
    assert seen == [True]
    assert outcomes[-1].kind == "azure:terraform.destroy" and outcomes[-1].status == "deleted"
    infra.refresh_from_db()
    assert infra.metadata["teardown_soft_deleted"] == [{"name": f"{resource_name(infra.id)}-kv", "location": "westeurope"}]
    assert infra.metadata["teardown_node_groups"] == [f"MC_{RG}_{resource_name(infra.id)}_westeurope"]


def test_consent_mode_revokes_through_the_tag_not_an_app_registration(infra):
    infra.provider_identity = {**infra.provider_identity, "trust_mode": "consent"}
    manual = _port(infra, footprint(infra)[0]).revoke_access(TeardownContext(infra=infra))
    kinds = {r.kind for r in manual}
    assert "azure:Microsoft.Resources/tags" in kinds and "azure:Microsoft.Graph/applications" not in kinds
    assert all(r.status == "manual" and not r.billable for r in manual)


def test_a_type_launchpad_cannot_delete_stays_a_leftover_with_commands(infra):
    cloud, _state, node_group = footprint(infra)  # the state account stays while "odd" is refused
    rid = f"{GROUP}/providers/Microsoft.Web/sites/odd"
    cloud.add(f"{ARM}{GROUP}/resources", f"{ARM}{rid}", {
        "id": rid, "type": "Microsoft.Web/sites", "name": "odd", "location": "westeurope",
        "tags": {"launchpad-infra": str(infra.id)}})
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    outcomes = port.sweep(ctx)
    odd = next(r for r in outcomes if r.name == "odd")
    assert odd.status == "present" and "no api-version" in odd.reason
    del cloud.items[node_group]
    report = port.verify(ctx)
    assert [r.name for r in report.blocking] == ["odd", _state]
    assert any(r.name == _state for r in report.leftovers)
    assert report.blocking[0].manual_commands[1] == f"az resource delete --ids {rid}"


def test_siblings_in_the_group_keep_the_state_account_and_the_shared_access(infra):
    cloud, state, node_group = footprint(infra)
    del cloud.items[node_group]
    ctx = TeardownContext(infra=infra, scope_siblings=[str(uuid.uuid4())])
    port = _port(infra, cloud)
    port.sweep(ctx)
    assert not cloud.gone(f"{ARM}{GROUP}/providers/Microsoft.Storage/storageAccounts/{state}")
    assert port.verify(ctx).ok
    kinds = {r.kind for r in port.revoke_access(ctx)}
    assert not kinds & {"azure:Microsoft.Authorization/roleDefinitions", "azure:Microsoft.Graph/applications",
                        "azure:Microsoft.Resources/resourceGroups"}


def test_arm_next_links_are_followed(infra):
    cloud, _state, _ = footprint(infra)
    cloud.page_size, cloud.page_style = 2, "arm"
    names = {r.name for r in _port(infra, cloud).inventory(TeardownContext(infra=infra))}
    assert {"web", "lp-db1", f"{resource_name(infra.id)}-logs"} <= names


def test_an_unreadable_node_group_name_is_an_unchecked_scope(infra):
    cloud, _state, node_group = footprint(infra)
    cluster = f"{ARM}{GROUP}/providers/Microsoft.ContainerService/managedClusters/{resource_name(infra.id)}"
    cloud.statuses[("GET", cluster)] = [(500, "boom")]
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    port.sweep(ctx)
    del cloud.items[node_group]
    report = port.verify(ctx)
    assert not report.ok and any("AKS node group" in s for s in report.unchecked_scopes)


def test_a_node_group_azure_is_still_deleting_is_not_a_leftover(infra):
    cloud, _state, node_group = footprint(infra)
    port, ctx = _port(infra, cloud), TeardownContext(infra=infra)
    port.sweep(ctx)
    cloud.items[node_group]["properties"] = {"provisioningState": "Deleting"}
    assert port.verify(ctx).ok


def test_no_way_to_sign_in_is_teardown_unavailable(infra):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.teardown import TeardownUnavailable

    def refuse(*_a):
        raise ProvisioningUnavailable("no sealed client secret")

    with patch.object(type(ADAPTERS["azure"]), "runtime_token", refuse), pytest.raises(TeardownUnavailable):
        _port(infra, footprint(infra)[0]).sweep(TeardownContext(infra=infra))
