"""VM (plain Docker host) compute kind: one catalog entry per provider, gated by VM_ENABLED
outside demo mode, simulated in demo mode, and never provisioned for real until the
provider's VM provisioner exists (plan/F10, "VM compute kind")."""
import uuid
from types import SimpleNamespace

import pytest
from api.cloud_providers.aws.iam_policy import policy_data as aws_policy_data
from api.cloud_providers.registry import ADAPTERS, adapter_for
from api.tests.test_multicloud_catalog_and_create import (
    AWS_BODY,
    AZURE_BODY,
    GCP_BODY,
    _create,
    creator,  # noqa: F401
)
from shared.cloud_catalog import (
    PROVIDERS,
    VM,
    compute_kind,
    is_kubernetes,
    is_vm,
    provider_of_compute,
)

pytestmark = pytest.mark.django_db

VM_IDS = {"aws": "ec2", "gcp": "gce", "azure": "azure_vm"}


def _infra(provider, compute_type, code, region):
    return SimpleNamespace(
        id=uuid.UUID("01a260c0-dc17-7ef9-9867-abed9f8e682f"), cloud_provider=provider,
        compute_type=compute_type, code=code, region=region, metadata={"aws_region": region},
        provider_identity={"resource_group": "launchpad-rg"},
    )


@pytest.mark.parametrize("provider,compute", VM_IDS.items())
def test_every_provider_has_one_vm_entry(provider, compute):
    assert [c.id for c in PROVIDERS[provider].compute if c.kind == VM] == [compute]
    assert compute_kind(compute) == VM
    assert is_vm(compute) and not is_kubernetes(compute)
    assert provider_of_compute(compute).id == provider


@pytest.mark.parametrize("demo,flag,real,enabled", [
    (True, False, False, True),
    (False, False, False, False),
    (False, True, False, False),
    (False, True, True, True),
])
def test_vm_is_enabled_in_demo_or_with_the_flag_and_a_real_provisioner(settings, demo, flag, real, enabled):
    settings.DEMO_MODE, settings.VM_ENABLED = demo, flag
    settings.REAL_PROVISIONING_PROVIDERS = frozenset(VM_IDS) if real else frozenset()
    for provider, compute in VM_IDS.items():
        aws_needs_only_the_flag = provider == "aws" and flag and not demo
        assert ADAPTERS[provider].compute_enabled(compute) is (enabled or aws_needs_only_the_flag)
    assert ADAPTERS["aws"].compute_enabled("ecs_fargate") is True


def test_create_refuses_vm_when_disabled(factory, creator, settings):  # noqa: F811
    settings.DEMO_MODE, settings.VM_ENABLED = False, False
    resp = _create(factory, creator, {**AWS_BODY, "compute_type": "ec2"})
    assert resp.status_code == 400
    assert "EC2 (Docker host) is not enabled" in str(resp.data)


@pytest.mark.parametrize("body,compute", [(AWS_BODY, "ec2"), (GCP_BODY, "gce"), (AZURE_BODY, "azure_vm")])
def test_create_vm_in_demo(factory, creator, settings, body, compute):  # noqa: F811
    settings.DEMO_MODE = True
    resp = _create(factory, creator, {**body, "compute_type": compute})
    assert resp.status_code == 201, resp.data
    assert resp.data["compute_type"] == compute


def test_vm_is_never_provisioned_for_real_without_the_provider_flag(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    aws = adapter_for("aws")
    assert aws.provisions_for_real("ecs_fargate") is True
    assert aws.provisions_for_real("eks") is True
    assert aws.provisions_for_real("ec2") is True
    for provider, compute in VM_IDS.items():
        if provider != "aws":
            assert adapter_for(provider).provisions_for_real(compute) is False


def test_worker_refuses_a_real_vm_infrastructure(monkeypatch, caplog):
    from api.services.terraform_worker import TerraformWorker

    infra = _infra("gcp", "gce", "acme-shop-prod", "us-central1")
    infra.is_mock = False
    monkeypatch.setattr("api.services.terraform_worker.is_dev_mode", lambda mode: False)
    monkeypatch.setattr("api.services.terraform_worker.Infrastructure.objects.get", lambda **kw: infra)
    monkeypatch.setattr(
        "api.services.terraform_worker.authenticate_infrastructure",
        lambda *_a, **_k: pytest.fail("a real VM infrastructure must not reach AWS"),
    )
    TerraformWorker.provision(str(infra.id), retry_count=99)
    assert "Provisioning failed" in caplog.text


def test_aws_demo_outputs_describe_an_ec2_docker_host():
    from api.mock.aws_fixtures import synthesize_environment_outputs

    infra = _infra("aws", "ec2", "210987654321", "us-east-1")
    out = synthesize_environment_outputs(infra, "us-east-1", "ec2")
    assert out["cluster_arn"].startswith("arn:aws:ec2:us-east-1:210987654321:instance/i-")
    assert out["alb_dns"].startswith("ec2-") and out["alb_dns"].endswith(".compute-1.amazonaws.com")
    assert out["alb_arn"] is None and out["target_group_arn"] is None
    assert synthesize_environment_outputs(infra, "eu-west-1", "ec2")["alb_dns"].endswith(
        ".eu-west-1.compute.amazonaws.com")
    lines = adapter_for("aws").demo_provision_stages(infra, "us-east-1", out, [])
    assert any("launching EC2 instance i-" in line for line in lines)
    assert any("Docker host ready" in line for line in lines)
    assert lines[-1] == "[MOCK] environment ACTIVE"


def test_aws_non_vm_demo_stages_are_unchanged():
    infra = _infra("aws", "ecs_fargate", "210987654321", "us-east-1")
    assert adapter_for("aws").demo_provision_stages(infra, "us-east-1", {}, []) == []


@pytest.mark.parametrize("provider,code,region,cluster_part,endpoint_end", [
    ("gcp", "acme-prod-123", "us-central1", "/zones/us-central1-b/instances/lp-", None),
    ("azure", "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f", "westeurope",
     "/Microsoft.Compute/virtualMachines/lp-", "-vm.westeurope.cloudapp.azure.com"),
])
def test_preview_demo_outputs_describe_a_docker_host(provider, code, region, cluster_part, endpoint_end):
    adapter = adapter_for(provider)
    infra = _infra(provider, VM_IDS[provider], code, region)
    out = adapter.demo_environment_outputs(infra, region, infra.compute_type)
    assert cluster_part in out["cluster_arn"]
    if endpoint_end:
        assert out["alb_dns"].endswith(endpoint_end)
    else:
        assert out["alb_dns"].startswith("34.")
    lines = adapter.demo_provision_stages(infra, region, out, [])
    assert any("Docker engine and the Caddy reverse proxy" in line for line in lines)
    assert lines[-1] == "[MOCK] environment ACTIVE"


def test_only_ec2_has_left_preview_among_the_vm_entries(settings):
    from api.views.capabilities import list_capabilities
    from rest_framework.test import APIRequestFactory

    settings.DEMO_MODE = True
    data = list_capabilities(APIRequestFactory().get("/x/")).data
    statuses = {c["id"]: c["status"] for p in data["providers"] for c in p["compute"]}
    assert statuses["ec2"] == "beta"
    assert {statuses[c] for c in ("gce", "azure_vm")} == {"preview"}
    assert statuses["ecs_fargate"] == "ga"
    aws = next(p for p in data["providers"] if p["id"] == "aws")
    assert aws["status"] == "ga"


AWS_VM_POLICY_VERSION = 10
# GCP's VM grants landed in v2 and were narrowed in v3; v4 (keyless trust) later changed every GCP document.
VM_POLICY_VERSIONS = {"aws": AWS_VM_POLICY_VERSION, "gcp": 2, "azure": 2}


@pytest.mark.parametrize("provider,compute", VM_IDS.items())
def test_vm_policy_documents_exist_and_leave_existing_types_unflagged(provider, compute):
    """Introducing the VM document did not change any other compute type's document. AWS's
    VM grants landed in v10; v11 (in-account builds) later changed every AWS document."""
    adapter = adapter_for(provider)
    intro = VM_POLICY_VERSIONS[provider]
    assert adapter.required_policy_version(compute) >= intro
    if provider == "aws":
        hashes = aws_policy_data.document_hashes()
        for other in PROVIDERS[provider].compute_ids():
            if other != compute:
                assert hashes[str(intro)][other] == hashes[str(intro - 1)][other]
        return
    hashes = adapter.policy_module().document_hashes()
    assert str(intro) in hashes[compute] and str(intro - 1) not in hashes[compute]
    for other in PROVIDERS[provider].compute_ids():
        if other != compute:
            assert hashes[other][str(intro)] == hashes[other][str(intro - 1)]


def test_a_beta_providers_vm_target_stays_preview():
    from shared.cloud_catalog import BETA, GA, PREVIEW, status_of

    assert status_of("gke_autopilot") == status_of("cloud_run") == status_of("aks") == BETA
    assert status_of("ec2") == BETA
    assert {status_of(c) for c in ("gce", "azure_vm")} == {PREVIEW}
    assert status_of("ecs_fargate") == status_of("eks") == status_of("byo_k8s") == GA
    assert status_of("nope") is None
