"""The Terraform root LayoutProvisioner would apply for a real GCP or Azure infrastructure, rendered by
the real adapter and checked with the real `terraform validate` (providers downloaded, no backend, no
cloud). Runs when terraform is on PATH and LAUNCHPAD_FAKECLOUD_TERRAFORM=1 (the test-fakecloud CI job).

What this proves: the rendered HCL is well-formed against the pinned google/azurerm provider schemas for
every compute type and database engine. What it cannot prove: that an apply succeeds in a real project."""
import os
import shutil
import subprocess
import uuid
from types import SimpleNamespace

import pytest
from api.cloud_providers.registry import ADAPTERS

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.fakecloud,
    pytest.mark.skipif(
        os.environ.get("LAUNCHPAD_FAKECLOUD_TERRAFORM") != "1" or shutil.which("terraform") is None,
        reason="needs terraform and LAUNCHPAD_FAKECLOUD_TERRAFORM=1 (the test-fakecloud CI job)",
    ),
]

SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
CASES = [
    ("gcp", "cloud_run"), ("gcp", "gke_autopilot"), ("gcp", "gce"),
    ("azure", "container_apps"), ("azure", "aks"), ("azure", "azure_vm"),
]


def _infra(provider, compute):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    if provider == "gcp":
        code, region, identity = "acme-prod-123", "us-central1", {
            "project_id": "acme-prod-123", "project_number": "123456789012", "trust_mode": "web_identity",
            "service_account_email": "launchpad-deployer@acme-prod-123.iam.gserviceaccount.com"}
    else:
        code, region, identity = SUBSCRIPTION, "westeurope", {
            "tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": str(uuid.uuid4()),
            "resource_group": "launchpad-acme", "trust_mode": "web_identity"}
    infra = Infrastructure.objects.create(
        user=user, name="tf", cloud_provider=provider, compute_type=compute, max_cpu=4, max_memory=8, code=code,
        region=region, organization_id=uuid.uuid4(), is_cloud_authenticated=True, provider_identity=identity,
        policy_version=ADAPTERS[provider].current_policy_version(),
    )
    environment = Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra, environment


def _databases(environment, provider):
    from api.models.database import Database

    engines = ("postgres", "mysql", "redis")
    rows = []
    for engine in engines:
        options = ADAPTERS[provider].database_options(engine)
        version, instance_class = options[0][0], options[1][0]
        rows.append(Database.objects.create(
            environment=environment, name=f"db-{engine}", engine=engine, engine_version=version,
            instance_class=instance_class, allocated_storage=20, status="PENDING",
            organization_id=environment.infrastructure.organization_id,
        ))
    return rows


@pytest.mark.parametrize("provider, compute", CASES, ids=[f"{p}-{c}" for p, c in CASES])
def test_the_rendered_root_validates_against_the_real_providers(tmp_path, provider, compute):
    adapter = ADAPTERS[provider]
    infra, environment = _infra(provider, compute)
    databases = _databases(environment, provider)
    config = adapter.render_terraform(infra, databases)
    work = tmp_path / "root"
    work.mkdir()
    (work / "main.tf").write_text(config)
    shutil.copytree(adapter.layout_for(compute).modules_dir / "modules", work / "modules",
                    ignore=shutil.ignore_patterns(".terraform", ".terraform.lock.hcl"))
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "TF_INPUT": "0"}
    cache = os.environ.get("TF_PLUGIN_CACHE_DIR")
    if cache:
        # terraform init refuses a cache dir that does not exist; one shared cache downloads each provider once.
        os.makedirs(cache, exist_ok=True)
        env.update(TF_PLUGIN_CACHE_DIR=cache, TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE="true")
    init = subprocess.run(["terraform", "init", "-backend=false", "-no-color", "-input=false"], cwd=work,
                          capture_output=True, text=True, env=env, timeout=600, check=False)
    assert init.returncode == 0, init.stdout + init.stderr
    validate = subprocess.run(["terraform", "validate", "-no-color"], cwd=work, capture_output=True, text=True, env=env,
                              timeout=300, check=False)
    assert validate.returncode == 0, validate.stdout + validate.stderr
    assert "Success!" in validate.stdout
    # The rendered root never carries a credential: tokens arrive through the provider's environment.
    for secret in ("ARM_CLIENT_SECRET", "private_key", "access_token", "client_secret"):
        assert secret not in config, secret


def test_render_requires_a_layout():
    with pytest.raises(ValueError):
        ADAPTERS["byo"].render_terraform(SimpleNamespace(compute_type="byo_k8s"))
