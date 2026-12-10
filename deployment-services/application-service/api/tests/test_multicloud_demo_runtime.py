"""F10 demo: deploy and rollback for gcp/azure demo applications go through the provider
runtime chosen by api/runtimes/registry.py; AWS keeps the existing ECS/EKS code (the
registry returns None for it). Real (non-demo) gcp/azure are refused readably."""
import re
import uuid

import pytest

from api.runtimes import registry
from api.runtimes import simulated as sim_mod

pytestmark = pytest.mark.django_db

AZURE_SUB = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"


@pytest.fixture(autouse=True)
def _demo(monkeypatch, schema_db):
    monkeypatch.setattr(sim_mod.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(sim_mod, "ENVIRONMENT_WAIT_SECONDS", 0)
    monkeypatch.setattr(registry, "is_dev_mode", lambda *_a, **_k: True)


def _stack(provider, compute, region, endpoint, *, is_mock=True, code="acme-demo-1", cluster="cluster"):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=owner, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=compute,
        max_cpu=4, max_memory=8, code=code, region=region, is_cloud_authenticated=True,
        organization_id=uuid.uuid4(),
    )
    Infrastructure.objects.filter(id=infra.id).update(is_mock=is_mock)
    infra.refresh_from_db()
    Environment.objects.create(infrastructure=infra, status="ACTIVE", alb_dns=endpoint, vpc_id="net",
                               cluster_arn=cluster, ecr_repository_url="registry")
    app = Application.objects.create(
        user=owner, infrastructure=infra, name="Web App", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="b" * 40, port=8080, alloted_cpu=0.25, alloted_memory=0.5,
        status="CREATED", organization_id=infra.organization_id,
    )
    return app


def _deploy(app):
    from api.services.application_deployment_service import ApplicationDeploymentService

    return ApplicationDeploymentService().deploy_application(app)


@pytest.mark.parametrize("provider,compute,region,endpoint,url", [
    ("gcp", "cloud_run", "europe-west1", "lp-1-x-ew.a.run.app", r"https://web-app-[0-9a-f]{10}-ew\.a\.run\.app"),
    ("gcp", "gke_autopilot", "us-central1", "34.1.2.3", r"http://34\.1\.2\.3/web-app"),
    ("azure", "container_apps", "eastus", "lp-1-abcd1234.eastus.azurecontainerapps.io",
     r"https://web-app\.lp-1-abcd1234\.eastus\.azurecontainerapps\.io"),
    ("azure", "aks", "centralindia", "lp-1.centralindia.cloudapp.azure.com",
     r"http://lp-1\.centralindia\.cloudapp\.azure\.com/web-app"),
])
def test_demo_deploy_produces_a_provider_url_and_a_deployment_record(provider, compute, region, endpoint, url):
    from api.models.deployment import Deployment

    app = _stack(provider, compute, region, endpoint, code="acme-demo-1" if provider == "gcp" else AZURE_SUB)
    deployed = _deploy(app)

    assert re.fullmatch(url, deployed)
    app.refresh_from_db()
    assert app.status == "ACTIVE" and app.deployment_url == deployed and app.error_message is None
    assert app.build_task_id.startswith("mock-task-sim-")
    record = Deployment.objects.get(application=app)
    assert record.status == "SUCCEEDED" and record.triggered_by == "DEPLOY"
    assert record.commit_sha == "b" * 40 and record.image_digest.startswith("sha256:")
    assert "amazonaws" not in deployed


def test_demo_deploy_walks_the_dashboard_statuses(monkeypatch):
    seen = []
    original = sim_mod.SimulatedRuntime._set_status

    def spy(application, value):
        seen.append(value)
        original(application, value)

    monkeypatch.setattr(sim_mod.SimulatedRuntime, "_set_status", staticmethod(spy))
    _deploy(_stack("gcp", "cloud_run", "us-central1", "x.a.run.app"))
    assert seen == ["BUILDING", "PUSHING_IMAGE", "DEPLOYING"]


def test_demo_build_ids_use_the_existing_mock_build_prefix():
    from aws.platform_builder import MOCK_TASK_ID_PREFIX

    app = _stack("azure", "aks", "eastus", "lp-1.eastus.cloudapp.azure.com", code=AZURE_SUB)
    _deploy(app)
    app.refresh_from_db()
    assert app.build_task_id == f"{MOCK_TASK_ID_PREFIX}{app.build_id}"


def test_demo_rollback_records_a_rollback_and_restores_the_target_size():
    from api.models.deployment import Deployment
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = _stack("gcp", "gke_autopilot", "us-central1", "34.9.9.9")
    _deploy(app)
    target = Deployment.objects.get(application=app)
    app.alloted_cpu = 1.0
    app.save()

    url = ApplicationDeploymentService().rollback_application(app, target)
    assert url == "http://34.9.9.9/web-app"
    app.refresh_from_db()
    assert app.status == "ACTIVE" and app.alloted_cpu == target.cpu
    rollback = Deployment.objects.get(application=app, triggered_by="ROLLBACK")
    assert rollback.status == "SUCCEEDED" and rollback.rolled_back_from_id == target.id


def test_deploy_fails_readably_when_the_environment_is_not_active():
    from api.models.deployment import Deployment
    from api.models.environment import Environment

    app = _stack("gcp", "cloud_run", "us-central1", "x.a.run.app")
    Environment.objects.filter(infrastructure=app.infrastructure).update(status="PROVISIONING")
    with pytest.raises(ValueError, match="not ACTIVE"):
        _deploy(app)
    app.refresh_from_db()
    assert app.status == "FAILED" and "not ACTIVE" in app.error_message
    assert not Deployment.objects.filter(application=app).exists()


def test_a_real_preview_infrastructure_is_refused_readably(monkeypatch):
    monkeypatch.setattr(registry, "is_dev_mode", lambda *_a, **_k: False)
    app = _stack("azure", "aks", "eastus", "x", is_mock=False, code=AZURE_SUB)
    with pytest.raises(registry.PreviewRuntimeUnavailable, match="Azure is in Preview"):
        _deploy(app)
    app.refresh_from_db()
    assert app.status == "FAILED" and "Azure is in Preview" in app.error_message


def test_a_refused_preview_deploy_is_acked_not_retried(monkeypatch):
    from unittest.mock import MagicMock

    from api.management.commands import run_worker

    ack, nack = MagicMock(), MagicMock()
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.ack_job", ack)
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.nack_job", nack)
    monkeypatch.setattr(run_worker, "execute_deploy_job", MagicMock(
        side_effect=registry.PreviewRuntimeUnavailable("GCP is in Preview")))
    run_worker.settle_deploy_job("app-1", {"action": "deploy"})
    ack.assert_called_once()
    nack.assert_not_called()


def test_aws_keeps_the_existing_code_path():
    app = _stack("aws", "ecs_fargate", "us-east-1", "dev-mock.us-east-1.elb.amazonaws.com", code="123456789012")
    assert registry.select_runtime(app) is None


def test_every_catalog_provider_has_a_runtime_entry():
    assert registry.missing_runtimes() == []


def test_infra_created_event_carries_region_and_identity_into_the_mirror():
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.repositories.infrastructure import InfrastructureRepository

    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra_id = uuid.uuid4()
    payload = {"id": infra_id, "user_id": owner.id, "name": "m", "cloud_provider": "gcp",
               "compute_type": "cloud_run", "max_cpu": 4, "max_memory": 8, "code": "acme-demo-1",
               "organization_id": str(uuid.uuid4()), "region": "asia-south1",
               "provider_identity": {"project_id": "acme-demo-1"}}
    repo = InfrastructureRepository()
    repo.upsert_infrastructure(payload)
    mirror = Infrastructure.objects.get(id=infra_id)
    assert mirror.region == "asia-south1" and mirror.provider_identity == {"project_id": "acme-demo-1"}
    assert mirror.compute_type == "cloud_run"

    repo.upsert_infrastructure({k: v for k, v in payload.items() if k not in ("region", "provider_identity")})
    mirror.refresh_from_db()
    assert mirror.region == "asia-south1", "an older event without region must not clear it"


AZ_ENV = f"/subscriptions/{AZURE_SUB}/resourceGroups/launchpad-rg/providers/Microsoft.App/managedEnvironments/lp-1-env"
AKS = f"/subscriptions/{AZURE_SUB}/resourceGroups/launchpad-rg/providers/Microsoft.ContainerService/managedClusters/lp-1"


@pytest.mark.parametrize("provider,compute,region,cluster,ref", [
    ("gcp", "cloud_run", "europe-west1", "projects/acme-demo-1/locations/europe-west1",
     "projects/acme-demo-1/locations/europe-west1/services/web-app"),
    ("gcp", "gke_autopilot", "us-central1", "projects/acme-demo-1/locations/us-central1/clusters/lp-1",
     "projects/acme-demo-1/locations/us-central1/clusters/lp-1/namespaces/web-app/deployments/web-app"),
    ("azure", "container_apps", "eastus", AZ_ENV,
     f"/subscriptions/{AZURE_SUB}/resourceGroups/launchpad-rg/providers/Microsoft.App/containerApps/web-app"),
    ("azure", "aks", "eastus", AKS, f"{AKS}/namespaces/web-app/deployments/web-app"),
])
def test_deploy_records_a_provider_service_ref_so_logs_and_metrics_see_it_deployed(
    provider, compute, region, cluster, ref,
):
    from api.services.owner_only import get_deployed_environment

    app = _stack(provider, compute, region, "endpoint.example", code="acme-demo-1" if provider == "gcp" else AZURE_SUB,
                 cluster=cluster)
    _deploy(app)
    app.refresh_from_db()
    assert app.service_arn == ref
    assert get_deployed_environment(app, app.infrastructure).status == "ACTIVE"


def test_deploy_waits_for_a_late_environment_mirror(monkeypatch):
    from api.models.environment import Environment

    app = _stack("gcp", "cloud_run", "us-central1", "x.a.run.app")
    Environment.objects.filter(infrastructure=app.infrastructure).update(status="PENDING")
    monkeypatch.setattr(sim_mod, "ENVIRONMENT_WAIT_SECONDS", 5)
    calls = {"n": 0}

    def arrive(*_a, **_k):
        calls["n"] += 1
        Environment.objects.filter(infrastructure=app.infrastructure).update(status="ACTIVE")

    monkeypatch.setattr(sim_mod.time, "sleep", arrive)
    assert _deploy(app).startswith("https://web-app-")
    assert calls["n"] >= 1


@pytest.mark.parametrize("provider,compute,code", [("gcp", "cloud_run", "acme-demo-1"), ("azure", "aks", AZURE_SUB)])
def test_runtime_logs_and_metrics_serve_a_deployed_demo_app(monkeypatch, settings, provider, compute, code):
    from aws import session as session_mod

    from api.services import app_metrics_service, runtime_logs_service
    from api.services.app_metrics_service import AppMetricsService
    from api.services.runtime_logs_service import RuntimeLogsService

    settings.ORGS_ENABLED = False
    for module in (session_mod, app_metrics_service):
        monkeypatch.setattr(module, "is_dev_mode", lambda *_a, **_k: True)
    monkeypatch.setattr(runtime_logs_service, "gate_mismatch", lambda infra: False)
    app = _stack(provider, compute, "eastus" if provider == "azure" else "us-central1", "endpoint.example", code=code)
    app.user.role = "super_admin"
    app.user.save()
    _deploy(app)

    logs = RuntimeLogsService().get_logs(user_id=app.user_id, app_id=app.id, container="app", minutes=5,
                                         cursor=None, previous=False)
    assert logs.compute_type == compute
    assert logs.event_count == len(logs.events)
    metrics = AppMetricsService().get_metrics(user_id=app.user_id, app_id=app.id, time_range="1h")
    assert metrics is not None
