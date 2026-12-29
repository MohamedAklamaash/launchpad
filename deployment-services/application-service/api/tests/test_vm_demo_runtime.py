"""VM (plain Docker host) compute: one runtime for every provider, chosen by compute kind.
Demo deploys simulate docker pull/run plus a Caddy route and serve http://<host>/<slug>;
real VM infrastructures are refused readably until the real runtime exists."""
import re

import pytest

from api.runtimes import registry
from api.runtimes.vm import HOST_PORT_BASE, HOST_PORT_SPAN, VmDemoRuntime
from api.tests.test_multicloud_demo_runtime import (  # noqa: F401
    AZURE_SUB,
    _demo,
    _deploy,
    _stack,
)

pytestmark = pytest.mark.django_db

HOSTS = [
    ("aws", "ec2", "us-east-1", "ec2-3-1-2-3.compute-1.amazonaws.com", "123456789012",
     "arn:aws:ec2:us-east-1:123456789012:instance/i-0abc"),
    ("gcp", "gce", "us-central1", "34.1.2.3", "acme-demo-1", "projects/acme-demo-1/zones/us-central1-b/instances/lp-1-vm"),
    ("azure", "azure_vm", "eastus", "lp-1-vm.eastus.cloudapp.azure.com", AZURE_SUB,
     f"/subscriptions/{AZURE_SUB}/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/lp-1-vm"),
]


@pytest.mark.parametrize("provider,compute,region,endpoint,code,cluster", HOSTS)
def test_vm_runtime_is_chosen_by_kind_for_every_provider(provider, compute, region, endpoint, code, cluster):
    app = _stack(provider, compute, region, endpoint, code=code, cluster=cluster)
    assert isinstance(registry.select_runtime(app), VmDemoRuntime)


@pytest.mark.parametrize("provider,compute,region,endpoint,code,cluster", HOSTS)
def test_vm_demo_deploy_serves_a_path_on_the_host(provider, compute, region, endpoint, code, cluster):
    from api.models.deployment import Deployment

    app = _stack(provider, compute, region, endpoint, code=code, cluster=cluster)
    url = _deploy(app)

    assert url == f"http://{endpoint}/web-app"
    app.refresh_from_db()
    assert app.status == "ACTIVE" and app.deployment_url == url
    assert app.service_arn == f"{cluster}/containers/web-app"
    assert Deployment.objects.get(application=app).status == "SUCCEEDED"


def test_vm_demo_rollback_keeps_the_host_url():
    from api.models.deployment import Deployment
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = _stack("gcp", "gce", "us-central1", "34.9.9.9")
    _deploy(app)
    target = Deployment.objects.get(application=app)
    app.alloted_cpu = 1.0
    app.save()

    assert ApplicationDeploymentService().rollback_application(app, target) == "http://34.9.9.9/web-app"
    app.refresh_from_db()
    assert app.alloted_cpu == target.cpu


def test_vm_deploy_lines_show_pull_run_and_route():
    app = _stack("aws", "ec2", "us-east-1", "ec2-3-1-2-3.compute-1.amazonaws.com", code="123456789012")
    lines = registry.simulated_deploy_lines(app, "sim-0123456789abcdef")
    port = VmDemoRuntime.host_port(app)
    assert HOST_PORT_BASE <= port < HOST_PORT_BASE + HOST_PORT_SPAN
    assert "simulated" in lines[0]
    assert any(line.startswith("docker pull ") for line in lines)
    assert any(re.search(rf"-p 127\.0\.0\.1:{port}:8080 ", line) for line in lines)
    assert any(f"route /web-app/* -> 127.0.0.1:{port}" in line for line in lines)


def test_non_vm_demo_builds_get_no_deploy_lines():
    app = _stack("gcp", "cloud_run", "us-central1", "x.a.run.app")
    assert registry.simulated_deploy_lines(app, "sim-1") == []


def test_mock_build_log_includes_the_vm_deploy_lines():
    from api.services.build_logs_service import _mock_build_lines

    app = _stack("azure", "azure_vm", "eastus", "lp-1-vm.eastus.cloudapp.azure.com", code=AZURE_SUB)
    lines = _mock_build_lines(app, "sim-0123456789abcdef")
    assert lines[-1].startswith("Health check on 127.0.0.1:")
    assert "Build finished" in lines


def test_a_real_vm_infrastructure_is_refused_readably(monkeypatch):
    monkeypatch.setattr(registry, "is_dev_mode", lambda *_a, **_k: False)
    app = _stack("gcp", "gce", "us-central1", "x", is_mock=False, code="acme-shop-prod")
    with pytest.raises(registry.PreviewRuntimeUnavailable, match=r"VM \(Docker host\) compute is in Preview"):
        _deploy(app)
    app.refresh_from_db()
    assert app.status == "FAILED"


@pytest.mark.parametrize("compute", ["ec2", "gce", "azure_vm"])
@pytest.mark.parametrize("cpu,memory", [(0.3, 0.7), (3, 5)])
def test_vm_apps_size_by_range_not_the_fargate_ladder(compute, cpu, memory):
    from types import SimpleNamespace

    from api.serializers.application import ApplicationCreateSerializer
    from api.services.application_service import ApplicationService

    ApplicationService._validate_compute_shape(SimpleNamespace(compute_type=compute), cpu, memory)
    data = {"alloted_cpu": cpu, "alloted_memory": memory}
    assert ApplicationCreateSerializer(context={"compute_type": compute}).validate(data) == data


def test_fargate_keeps_the_ladder():
    from types import SimpleNamespace

    from api.services.application_service import ApplicationService

    with pytest.raises(ValueError, match="Invalid CPU value"):
        ApplicationService._validate_compute_shape(SimpleNamespace(compute_type="ecs_fargate"), 0.3, 0.7)


def test_compute_type_migration_matches_the_enum():
    import importlib
    from pathlib import Path

    from shared.enums.orchestrator import ComputeType

    names = sorted(p.stem for p in (Path(__file__).resolve().parents[1] / "migrations").glob("0*.py"))
    latest = [
        op.field.choices
        for name in names
        for op in importlib.import_module(f"api.migrations.{name}").Migration.operations
        if getattr(op, "name", None) == "compute_type" and getattr(op, "field", None) is not None
    ][-1]
    assert latest == ComputeType.choices
