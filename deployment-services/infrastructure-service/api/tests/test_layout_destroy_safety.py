"""What a GCP or Azure destroy needs so it removes everything: Cloud SQL deletion protection is
switched off in the state first (only for instances that exist), the service-networking peering
does not block the destroy, the Log Analytics workspace is deleted for good, and resources the
runtime creates outside Terraform carry the infrastructure's labels so a sweep finds them.
Terraform and the clouds are faked; nothing here has run against a real account."""
import contextlib
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.cloud_providers import runtime_operations as ro
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.terraform_layout import INFRA_ROOT
from api.services import layout_provisioner as lp_mod
from api.services.layout_provisioner import UnprotectStep
from api.services.terraform_worker import TerraformWorker

pytestmark = pytest.mark.django_db

PROJECT = "acme-prod-123"


@pytest.fixture(autouse=True)
def _real(settings, monkeypatch):
    from api.services import terraform_worker as tw_mod

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})
    monkeypatch.setattr(tw_mod, "is_dev_mode", lambda *_a, **_k: False)


def _gcp_infra(compute="cloud_run"):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="gcp", compute_type=compute,
        max_cpu=4, max_memory=8, code=PROJECT, region="us-central1", organization_id=uuid.uuid4(),
        is_cloud_authenticated=True, provider_identity={"project_id": PROJECT},
    )
    env = Environment.objects.create(infrastructure=infra, status="ACTIVE")
    return infra, env


def _db(env, engine, name):
    from api.models.database import Database

    return Database.objects.create(environment=env, name=name, engine=engine, engine_version="16" if engine != "redis" else "7.2",
                                   instance_class="db-f1-micro" if engine != "redis" else "BASIC_M1",
                                   allocated_storage=20, status="ACTIVE")


def _module_body(config, module):
    match = re.search(rf'module "{module}" {{\n(.*?)\n}}', config, re.DOTALL)
    assert match, f"module {module} not rendered"
    return match.group(1)


def test_cloud_sql_stays_protected_when_provisioning_and_is_unprotected_for_teardown():
    infra, env = _gcp_infra()
    sql, redis = _db(env, "postgres", "orders"), _db(env, "redis", "cache")
    adapter = ADAPTERS["gcp"]

    normal = adapter.render_terraform(infra, [sql, redis])
    teardown = adapter.render_terraform(infra, [sql, redis], teardown=True)

    assert re.search(r"deletion_protection\s+= true", _module_body(normal, sql.module_name()))
    assert re.search(r"deletion_protection\s+= false", _module_body(teardown, sql.module_name()))
    assert "deletion_protection" not in _module_body(normal, redis.module_name())
    assert normal.count("deletion_protection") == 1


def test_azure_layout_has_no_protected_engines_and_deletes_the_workspace_for_good():
    layout = ADAPTERS["azure"].layout_for("container_apps")
    assert layout.protected_engines == ()
    features = layout.provider["features"]
    assert features["log_analytics_workspace"] == {"permanently_delete_on_destroy": True}
    assert features["key_vault"]["purge_soft_delete_on_destroy"] is False


def test_module_destroy_blockers_are_off():
    gcp = INFRA_ROOT / "gcp" / "modules"
    assert 'deletion_policy = "ABANDON"' in (gcp / "vpc" / "main.tf").read_text()
    assert re.search(r"deletion_protection\s*=\s*false", (gcp / "gke_autopilot" / "main.tf").read_text())
    vault = (INFRA_ROOT / "azure" / "modules" / "keyvault" / "main.tf").read_text()
    assert re.search(r"purge_protection_enabled\s*=\s*false", vault)
    for tf in Path(INFRA_ROOT).glob("*/modules/*/main.tf"):
        assert "prevent_destroy" not in tf.read_text(), tf


def test_unprotect_targets_only_managed_resources_already_in_the_state():
    step = UnprotectStep(["module.db_a", "module.db_b"])
    state = [
        "module.network.google_compute_network.this",
        "module.db_a.google_sql_database_instance.this",
        "module.db_a.random_password.admin",
        "module.db_a.data.google_project.this",
        "module.db_ab.google_sql_database_instance.this",
    ]
    assert step.targets(state) == [
        "module.db_a.google_sql_database_instance.this",
        "module.db_a.random_password.admin",
    ]
    assert step.targets(["module.network.google_compute_network.this"]) == []


class FakeTerraform:
    def __init__(self, state=""):
        self.state = state
        self.calls = []
        self.config = None

    def __call__(self, cmd, cwd, env, **_kw):
        self.calls.append(cmd[1:])
        if cmd[1] == "init":
            self.config = (cwd / "main.tf").read_text()
        if cmd[1] == "state":
            return SimpleNamespace(returncode=0, stdout=self.state, stderr="")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")


def _destroy(infra, fake):
    adapter = ADAPTERS["gcp"]
    with patch.object(lp_mod.subprocess, "run", side_effect=fake), \
            patch.object(type(adapter), "provisioning_credentials", lambda *_a: {"GOOGLE_PROJECT": PROJECT}), \
            patch.object(type(adapter), "terraform_session",
                         lambda _self, _infra, creds: contextlib.nullcontext(creds)):
        TerraformWorker.destroy(str(infra.id), nuke=True)


def test_gcp_destroy_unprotects_the_existing_instance_then_destroys():
    from api.models.environment import Environment

    infra, env = _gcp_infra()
    sql = _db(env, "postgres", "orders")
    address = f"module.{sql.module_name()}.google_sql_database_instance.this"
    fake = FakeTerraform(state=f"module.network.google_compute_network.this\n{address}\n")
    _destroy(infra, fake)

    verbs = [c[0] for c in fake.calls]
    assert verbs == ["init", "state", "apply", "destroy"]
    apply = fake.calls[2]
    assert "-refresh=false" in apply and f"-target={address}" in apply
    assert [a for a in apply if a.startswith("-target")] == [f"-target={address}"]
    assert re.search(r"deletion_protection\s+= false", fake.config)
    assert Environment.objects.get(id=env.id).status == "DESTROYED"


def test_gcp_destroy_of_a_never_created_database_applies_nothing():
    infra, env = _gcp_infra()
    _db(env, "mysql", "orders")
    fake = FakeTerraform(state="module.network.google_compute_network.this\n")
    _destroy(infra, fake)
    assert [c[0] for c in fake.calls] == ["init", "state", "destroy"]


def test_gcp_destroy_with_no_state_yet_still_destroys():
    infra, env = _gcp_infra()
    _db(env, "postgres", "orders")
    fake = FakeTerraform()
    fake_state = fake.__call__

    def no_state(cmd, cwd, env, **kw):
        if cmd[1] == "state":
            fake.calls.append(cmd[1:])
            return SimpleNamespace(returncode=1, stdout="", stderr="No state file was found!")
        return fake_state(cmd, cwd, env, **kw)

    _destroy(infra, no_state)
    assert [c[0] for c in fake.calls] == ["init", "state", "destroy"]


def test_gcp_destroy_without_protected_databases_goes_straight_to_destroy():
    infra, env = _gcp_infra()
    _db(env, "redis", "cache")
    fake = FakeTerraform()
    _destroy(infra, fake)
    assert [c[0] for c in fake.calls] == ["init", "destroy"]


@pytest.mark.parametrize("provider,key", [("gcp", "labels"), ("azure", "tags")])
def test_runtime_deploy_labels_the_service_with_its_infrastructure(provider, key):
    spec = ro.load_operations(provider)["deploy"]
    labels = spec["steps"][0]["body"][key]
    assert labels == {"managed-by": "launchpad", "launchpad-infra": "{infra_id}", "launchpad-managed": "true"}
