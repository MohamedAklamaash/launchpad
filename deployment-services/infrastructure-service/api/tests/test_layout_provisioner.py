"""Real GCP/Azure provisioning through the generic LayoutProvisioner (never run against a real
account: terraform and ARM are faked here). Off unless REAL_PROVISIONING_PROVIDERS lists the
provider; no AWS call on either path; no auto-destroy on failure; secrets never reach logs."""
import base64
import json
import os
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.azure import state_backend
from api.cloud_providers.registry import ADAPTERS
from api.services import layout_provisioner as lp_mod
from api.services import terraform_worker as tw_mod
from api.services.terraform_worker import TerraformWorker

pytestmark = pytest.mark.django_db

SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SECRET = "azure-client-secret-never-logged-~42"


@pytest.fixture(autouse=True)
def _real_mode(monkeypatch, settings, django_capture_on_commit_callbacks):
    monkeypatch.setattr(tw_mod, "is_dev_mode", lambda *_a, **_k: False)
    monkeypatch.setattr(tw_mod.threading, "Thread", MagicMock())
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})
    with django_capture_on_commit_callbacks(execute=True):
        yield


def _infra(provider, compute, code, region, identity, credential=None):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=compute,
        max_cpu=4, max_memory=8, code=code, region=region, provider_identity=identity,
        organization_id=uuid.uuid4(), is_cloud_authenticated=True,
    )
    if credential:
        from api.services.provider_onboarding import seal_provider_credential

        Infrastructure.objects.filter(id=infra.id).update(provider_credential=seal_provider_credential(credential))
        infra.refresh_from_db()
    env = Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra, env


def _azure(compute="container_apps"):
    return _infra("azure", compute, SUBSCRIPTION, "westeurope", {
        "tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT, "resource_group": "launchpad-acme",
    }, credential=SECRET)


class FakeTerraform:
    def __init__(self, outputs=None, fail_on=None, stderr="Error: boom"):
        self.outputs = outputs or {}
        self.fail_on = fail_on
        self.stderr = stderr
        self.calls = []
        self.config = None

    def __call__(self, cmd, cwd, env, **_kw):
        self.calls.append((cmd[1], env))
        if cmd[1] == "init":
            self.config = (cwd / "main.tf").read_text()
            assert (cwd / "modules").is_dir()
        if cmd[1] == self.fail_on:
            return SimpleNamespace(returncode=1, stdout=f"echo {env.get('ARM_CLIENT_SECRET')}", stderr=self.stderr)
        if cmd[1] == "output":
            return SimpleNamespace(returncode=0, stdout=json.dumps({k: {"value": v} for k, v in self.outputs.items()}),
                                   stderr="")
        return SimpleNamespace(returncode=0, stdout=f"applied with {env.get('ARM_CLIENT_SECRET')}", stderr="")


def _run(infra, fake, method="provision"):
    with patch.object(lp_mod.subprocess, "run", side_effect=fake), \
            patch.object(ADAPTERS["azure"], "ensure_state_backend") as backend, \
            patch.object(tw_mod, "authenticate_infrastructure", side_effect=AssertionError("no AWS auth")), \
            patch.object(TerraformWorker, "_exec_tf", side_effect=AssertionError("no AWS terraform")):
        getattr(TerraformWorker, method)(str(infra.id))
    return backend


def test_flag_gates_real_provisioning(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    assert ADAPTERS["aws"].provisions_for_real("ecs_fargate") is True
    assert ADAPTERS["aws"].provisions_for_real("eks") is True
    assert ADAPTERS["aws"].provisions_for_real("ec2") is False
    assert ADAPTERS["gcp"].provisions_for_real("cloud_run") is False
    assert ADAPTERS["azure"].provisions_for_real("aks") is False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure", "aws"})
    assert ADAPTERS["azure"].provisions_for_real("aks") is True
    assert ADAPTERS["aws"].provisions_for_real("ec2") is True
    assert ADAPTERS["gcp"].provisions_for_real("cloud_run") is False


def test_azure_provisions_through_the_layout_and_saves_environment_outputs():
    from api.models.database import Database
    from api.models.environment import Environment

    infra, env = _azure()
    db = Database.objects.create(environment=env, name="orders", engine="postgres", engine_version="16",
                                 instance_class="B_Standard_B1ms", allocated_storage=32, status="PENDING")
    mod = db.module_name()
    fake = FakeTerraform(outputs={
        "vpc_id": "/subscriptions/x/vnet", "cluster_arn": "/subscriptions/x/env",
        "alb_dns": "lp-1.westeurope.azurecontainerapps.io", "ecr_repository_url": "lpabc.azurecr.io",
        f"{mod}_endpoint": "lp-db.postgres.database.azure.com", f"{mod}_port": 5432,
        f"{mod}_secret_arn": "https://lp-kv.vault.azure.net/secrets/lp-db-credentials",
    })
    backend = _run(infra, fake)

    env = Environment.objects.get(id=env.id)
    assert env.status == "ACTIVE", env.error_message
    assert env.alb_dns == "lp-1.westeurope.azurecontainerapps.io"
    assert env.ecr_repository_url == "lpabc.azurecr.io"
    assert SECRET not in env.logs
    assert f"[OUTPUT] parsed keys: network, cluster, endpoint, registry, {mod}.endpoint, {mod}.port, {mod}.secret" in env.logs
    db.refresh_from_db()
    assert (db.status, db.host, db.port) == ("ACTIVE", "lp-db.postgres.database.azure.com", 5432)
    assert [c for c, _ in fake.calls] == ["init", "apply", "output"]
    assert fake.calls[1][1]["ARM_CLIENT_SECRET"] == SECRET
    assert fake.calls[1][1]["ARM_SUBSCRIPTION_ID"] == SUBSCRIPTION
    assert not any(k.startswith("AWS_") for k in fake.calls[1][1])
    assert 'backend "azurerm"' in fake.config and f'module "{mod}"' in fake.config
    assert 'source = "./modules/container_apps"' in fake.config
    backend.assert_called_once()


def test_failed_apply_is_not_rolled_back_and_redacts_the_secret():
    from api.models.environment import Environment

    infra, env = _azure("aks")
    fake = FakeTerraform(fail_on="apply", stderr=f"Error: 403 for client secret {SECRET}")
    _run(infra, fake)
    env = Environment.objects.get(id=env.id)
    assert env.status == "ERROR"
    assert "Nothing was rolled back" in env.error_message
    assert SECRET not in env.error_message and SECRET not in (env.logs or "")
    assert "destroy" not in [c for c, _ in fake.calls]


def test_gcp_connected_before_keyless_access_runs_no_terraform():
    from api.models.environment import Environment

    infra, env = _infra("gcp", "cloud_run", "acme-prod-123", "us-central1", {
        "project_id": "acme-prod-123",
        "service_account_email": "launchpad-deployer@acme-prod-123.iam.gserviceaccount.com",
    })
    fake = FakeTerraform()
    _run(infra, fake)
    env = Environment.objects.get(id=env.id)
    assert env.status == "ERROR"
    assert "before keyless access" in env.error_message, env.error_message
    assert fake.calls == []


def test_azure_without_a_sealed_secret_refuses():
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure

    infra, env = _azure()
    Infrastructure.objects.filter(id=infra.id).update(provider_credential=None)
    fake = FakeTerraform()
    _run(infra, fake)
    assert "no sealed client secret" in Environment.objects.get(id=env.id).error_message
    assert fake.calls == []


def test_destroy_runs_terraform_destroy_only():
    from api.models.environment import Environment

    infra, env = _azure()
    fake = FakeTerraform()
    _run(infra, fake, method="destroy")
    assert Environment.objects.get(id=env.id).status == "DESTROYED"
    assert [c for c, _ in fake.calls] == ["init", "destroy"]


def test_flag_off_keeps_the_no_real_provisioner_refusal(settings):
    from api.models.environment import Environment

    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    infra, env = _azure()
    fake = FakeTerraform()
    with patch.object(lp_mod.subprocess, "run", side_effect=fake):
        TerraformWorker.provision(str(infra.id))
    assert fake.calls == []
    assert Environment.objects.get(id=env.id).status not in ("PROVISIONING", "UPDATING", "ACTIVE")


@pytest.mark.parametrize("method", ["provision", "destroy"])
def test_flag_off_never_runs_terraform_even_with_a_sealed_secret(settings, method):
    from api.models.environment import Environment

    infra, env = _azure()
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    fake = FakeTerraform()
    with patch.object(lp_mod.subprocess, "run", side_effect=fake):
        from api.services.layout_provisioner import LayoutProvisioner

        getattr(LayoutProvisioner(ADAPTERS["azure"]), method)(infra)
    env = Environment.objects.get(id=env.id)
    assert fake.calls == []
    assert env.status == "ERROR"
    assert env.error_message == "Refusing to run Terraform for Azure: real provisioning is not enabled for this provider"


def test_worker_destroy_with_the_flag_off_runs_no_terraform(settings):
    from api.models.environment import Environment

    infra, env = _azure()
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    fake = FakeTerraform()
    _run(infra, fake, method="destroy")
    assert fake.calls == []
    assert Environment.objects.get(id=env.id).status != "DESTROYED"


class FakeArm:
    def __init__(self, account_put=200, states=("Creating", "Succeeded"), token_status=200):
        self.account_put = account_put
        self.states = list(states)
        self.token_status = token_status
        self.puts = []

    def post(self, url, data, timeout):
        assert data["client_secret"] == SECRET and data["scope"] == "https://management.azure.com/.default"
        return SimpleNamespace(status_code=self.token_status, json=lambda: {"access_token": "tok"})

    def put(self, url, params, json, headers, timeout):
        self.puts.append((url, json))
        status = self.account_put if url.endswith("lptfabc") else 201
        body = {"error": {"code": "StorageAccountAlreadyTaken"}} if status == 409 else {}
        return SimpleNamespace(status_code=status, json=lambda: body)

    def get(self, url, params, headers, timeout):
        state = self.states.pop(0)
        return SimpleNamespace(status_code=200, json=lambda: {"properties": {"provisioningState": state}})


def _bootstrap(arm):
    state_backend.ensure_state_backend(
        credentials={"ARM_TENANT_ID": TENANT, "ARM_SUBSCRIPTION_ID": SUBSCRIPTION, "ARM_CLIENT_ID": CLIENT,
                     "ARM_CLIENT_SECRET": SECRET},
        resource_group="launchpad-acme", region="westeurope", account="lptfabc",
        session=arm, sleep=lambda _s: None, clock=lambda: 0,
    )


def test_state_backend_creates_a_private_account_then_the_container_in_the_resource_group():
    arm = FakeArm()
    _bootstrap(arm)
    (account_url, account), (container_url, _) = arm.puts
    assert "/resourceGroups/launchpad-acme/providers/Microsoft.Storage/storageAccounts/lptfabc" in account_url
    assert account["properties"]["allowBlobPublicAccess"] is False
    assert account["properties"]["allowSharedKeyAccess"] is False
    assert container_url.endswith("/blobServices/default/containers/tfstate")


def test_state_backend_reports_a_squatted_name():
    with pytest.raises(state_backend.StateBackendError, match="StorageAccountAlreadyTaken"):
        _bootstrap(FakeArm(account_put=409))


def test_state_backend_reports_a_failed_sign_in_without_the_secret():
    with pytest.raises(state_backend.StateBackendError) as e:
        _bootstrap(FakeArm(token_status=401))
    assert SECRET not in str(e.value)


def test_azure_backend_errors_surface_as_provisioning_unavailable():
    infra, _ = _azure()
    with patch.object(state_backend, "ensure_state_backend", side_effect=state_backend.StateBackendError("x")), \
            pytest.raises(ProvisioningUnavailable):
        ADAPTERS["azure"].ensure_state_backend(infra, ADAPTERS["azure"].provisioning_credentials(infra))
