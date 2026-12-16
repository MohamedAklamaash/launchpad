"""The GCP and Azure TeardownPorts driven by the real orchestrator (NukeWorker -> TeardownOrchestrator)
against the fake clouds: the run completes, the certificate says nothing billable is left, Launchpad's
own access stays a manual customer step with the script command, and nothing that is not ours goes."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.terraform_layout import resource_name
from api.tests import test_azure_teardown as az
from api.tests import test_gcp_teardown as gcp
from api.tests.test_teardown_orchestrator import APPS_OK, _latest_run, _request, _run

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr("api.services.nuke_service.InfraQueue", MagicMock())
    monkeypatch.setattr("api.services.nuke_worker.NotificationService", MagicMock())
    monkeypatch.setattr("api.services.notification.NotificationService.send_destroy_success", MagicMock())
    monkeypatch.setattr("api.services.nuke_worker._nuke_applications", lambda infra_id: APPS_OK)
    monkeypatch.setattr("api.services.teardown_orchestrator.application_inventory", lambda infra_id: [])
    monkeypatch.setattr("api.services.teardown_orchestrator.time.sleep", lambda s: None)


def _orchestrate(provider, infra, cloud):
    from api.models.environment import Environment
    from api.models.user import User

    adapter = ADAPTERS[provider]
    real = type(adapter).teardown

    def teardown(self, target):
        port = real(self, target)
        port._session = cloud
        return port

    def destroy(target):
        Environment.objects.filter(infrastructure=target).update(status="DESTROYED")

    User.objects.filter(id=infra.user_id).update(role="super_admin")
    with patch.object(type(adapter), "teardown", teardown), \
            patch.object(type(adapter), "teardown_is_simulated", staticmethod(lambda target: False)), \
            patch.object(type(adapter), "provisioner_for", lambda *_a: SimpleNamespace(destroy=destroy)), \
            patch.object(type(adapter), "_deployer_token", lambda *_a: SimpleNamespace(token="tok"), create=True), \
            patch.object(type(adapter), "runtime_token", lambda *_a: "tok"):
        response = _request("post", User.objects.get(id=infra.user_id), str(infra.id), data={"confirm_name": infra.name})
        assert response.status_code == 202, response.data
        _run(infra.id)
    return _latest_run(infra.id)


def _assert_certificate(run, script):
    assert run.status == "COMPLETED", (run.steps, run.leftovers)
    assert [s["key"] for s in run.steps][2:7] == ["destroy", "sweep", "verify", "revoke_access", "verify_access_revoked"]
    certificate = run.report["certificate"]
    assert certificate["nothing_billable_left"] and not certificate["access_removed"]
    assert certificate["manual"] and all(script in m["manual_commands"][0] for m in certificate["manual"])
    return certificate


def test_gcp_runs_to_a_certificate_through_the_orchestrator(settings):
    import uuid

    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name="shop", cloud_provider="gcp", compute_type="gke_autopilot", max_cpu=4, max_memory=8,
        code=gcp.PROJECT, region=gcp.REGION, is_cloud_authenticated=True,
        provider_identity={"project_id": gcp.PROJECT, "project_number": gcp.NUMBER, "trust_mode": "web_identity",
                           "service_account_email": f"launchpad-deployer@{gcp.PROJECT}.iam.gserviceaccount.com"},
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    cloud = gcp.footprint(infra)
    run = _orchestrate("gcp", infra, cloud)
    _assert_certificate(run, "delete_gcp_launchpad.sh")
    assert f"https://sqladmin.googleapis.com/v1/projects/{gcp.PROJECT}/instances/customer-db" in cloud.items
    assert not [u for u in cloud.items if resource_name(infra.id) in u]


def test_azure_runs_to_a_certificate_with_the_retained_vault(settings):
    import uuid

    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name="shop", cloud_provider="azure", compute_type="aks", max_cpu=4, max_memory=8, code=az.SUB,
        region="westeurope", is_cloud_authenticated=True,
        provider_identity={"tenant_id": az.TENANT, "subscription_id": az.SUB, "resource_group": az.RG,
                           "client_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", "trust_mode": "web_identity"},
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    cloud, _state, node_group = az.footprint(infra)
    name = resource_name(infra.id)
    cloud.on_delete[f"{az.ARM}{az.GROUP}/providers/Microsoft.ContainerService/managedClusters/{name}"] = [node_group]
    run = _orchestrate("azure", infra, cloud)
    certificate = _assert_certificate(run, "delete_azure_launchpad.sh")
    assert [r["name"] for r in certificate["retained"]] == [f"{name}-kv"]
    assert certificate["usd_per_day_remaining"] == 0
    assert f"{az.ARM}{az.GROUP}/providers/Microsoft.Storage/storageAccounts/customerdata" in cloud.items
