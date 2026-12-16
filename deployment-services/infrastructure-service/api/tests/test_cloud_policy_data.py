import json
import shutil

import pytest
from api.cloud_providers import cloud_policy_generate
from api.cloud_providers.azure import policy_data as azure
from api.cloud_providers.gcp import policy_data as gcp


@pytest.mark.parametrize("data", [gcp, azure])
def test_every_compute_type_requires_the_version_its_document_last_changed_in(data):
    hashes = data.document_hashes()
    for compute_type in data.COMPUTE_TYPES:
        versions = sorted(hashes[compute_type], key=int)
        changed = [v for i, v in enumerate(versions) if i == 0 or hashes[compute_type][v] != hashes[compute_type][versions[i - 1]]]
        assert data.required_version_for(compute_type) == int(changed[-1]) <= data.current_version()
        assert versions[-1] == str(data.current_version())


@pytest.mark.parametrize("data,bad", [(gcp, "eks"), (azure, "ecs_fargate")])
def test_unknown_compute_type_is_refused(data, bad):
    with pytest.raises(ValueError):
        data.required_version_for(bad)


def test_committed_policies_pass_the_gate():
    assert cloud_policy_generate.run(write=False) == 0


def test_gcp_deployer_cannot_grant_itself_more_or_impersonate_other_accounts():
    for compute_type in gcp.COMPUTE_TYPES:
        roles = gcp.deployer_project_roles(compute_type)
        assert "roles/iam.serviceAccountUser" not in roles
        assert not {"roles/owner", "roles/editor", "roles/resourcemanager.projectIamAdmin",
                    "roles/iam.securityAdmin", "roles/iam.serviceAccountTokenCreator",
                    "roles/secretmanager.admin", "roles/secretmanager.secretAccessor"} & set(roles)
    assert gcp.deployer_roles_on_runtime_sa() == ["roles/iam.serviceAccountUser"]


def test_gcp_gce_has_no_project_wide_compute_admin_and_its_custom_role_is_conditioned():
    roles = gcp.deployer_project_roles("gce")
    assert not {"roles/compute.instanceAdmin.v1", "roles/compute.instanceAdmin", "roles/compute.securityAdmin",
                "roles/compute.admin"} & set(roles)
    conditions = gcp.deployer_role_conditions("gce")
    custom = [role for role in roles if gcp.custom_role_id(role)]
    assert custom and set(custom) <= set(conditions)
    expression = conditions[custom[0]]["expression"]
    for resource_type in ("Instance", "Disk", "Firewall"):
        assert f"resource.type == 'compute.googleapis.com/{resource_type}'" in expression
        assert f"resource.type != 'compute.googleapis.com/{resource_type}'" in expression
    permissions = gcp.custom_roles("gce")[gcp.custom_role_id(custom[0])]["permissions"]
    assert not [p for p in permissions if p.endswith(".setIamPolicy") or ".snapshots." in p
                or p in {"compute.images.create", "compute.projects.setCommonInstanceMetadata",
                         "compute.instances.osAdminLogin", "compute.disks.createSnapshot"}]
    assert not [p for p in permissions if p.endswith(".list")], "list permissions fail closed under a name condition"


def test_gcp_gce_narrowing_flags_only_gce_infrastructures():
    hashes = gcp.document_hashes()
    assert hashes["gce"]["3"] != hashes["gce"]["2"], "v3 narrowed the gce grants"
    assert hashes["cloud_run"]["3"] == hashes["cloud_run"]["2"]
    assert hashes["gke_autopilot"]["3"] == hashes["gke_autopilot"]["2"]


def test_gcp_keyless_trust_flags_every_gcp_infrastructure():
    """v4 adds the trust check's role, the federation APIs and the state bucket to every document, and
    v5 the in-account builder: each infrastructure must re-run the setup command to get them."""
    for compute_type in gcp.COMPUTE_TYPES:
        assert gcp.required_version_for(compute_type) == gcp.current_version() == 5
        assert "roles/cloudbuild.builds.editor" in gcp.deployer_project_roles(compute_type)
        assert "roles/iam.workloadIdentityPoolViewer" in gcp.deployer_project_roles(compute_type)
        assert {"sts.googleapis.com", "iamcredentials.googleapis.com"} <= set(gcp.apis())
    assert gcp.custom_roles("cloud_run") == {} and gcp.deployer_role_conditions("cloud_run") == {}


def test_gcp_compute_roles_stay_with_their_compute_type():
    assert "roles/container.admin" in gcp.deployer_project_roles("gke_autopilot")
    assert "roles/container.admin" not in gcp.deployer_project_roles("cloud_run")
    assert "roles/run.admin" in gcp.deployer_project_roles("cloud_run")
    assert "roles/run.admin" not in gcp.deployer_project_roles("gke_autopilot")


def test_azure_role_cannot_assign_roles_or_reach_secrets():
    for compute_type in azure.COMPUTE_TYPES:
        actions = azure.actions(compute_type)
        assert not [a for a in actions if a.startswith(("Microsoft.Authorization", "Microsoft.KeyVault", "*"))]
        assert not [a for a in actions if a.startswith("Microsoft.Storage")]
        doc = azure.document(compute_type)
        assert doc["AssignableScopes"] == [azure.SCOPE_PLACEHOLDER]
        assert doc["DataActions"] == [] and doc["NotDataActions"] == []


def test_azure_compute_actions_stay_with_their_compute_type():
    assert "Microsoft.ContainerService/managedClusters/*" in azure.actions("aks")
    assert "Microsoft.ContainerService/managedClusters/*" not in azure.actions("container_apps")
    assert "Microsoft.App/containerApps/*" in azure.actions("container_apps")


@pytest.mark.parametrize("provider,old,new", [
    ("gcp", "roles/run.admin", "roles/run.developer"),
    ("azure", "Microsoft.Cache/redis/*", "Microsoft.Cache/*"),
])
def test_changing_a_released_grant_without_a_bump_fails(tmp_path, monkeypatch, provider, old, new):
    fake_root = tmp_path / "cloud_providers"
    for name in cloud_policy_generate.PROVIDERS:
        shutil.copytree(cloud_policy_generate.HERE / name, fake_root / name)
    policy = fake_root / provider / "policy.json"
    policy.write_text(policy.read_text().replace(old, new))
    monkeypatch.setattr(cloud_policy_generate, "HERE", fake_root)
    monkeypatch.setattr(cloud_policy_generate, "PROVIDERS", (provider,))
    monkeypatch.setattr(cloud_policy_generate, "targets", list)

    assert cloud_policy_generate.run(write=False) == 1
    assert cloud_policy_generate.run(write=True) == 1

    raw = json.loads(policy.read_text())
    raw["version"] += 1
    policy.write_text(json.dumps(raw))
    assert cloud_policy_generate.run(write=True) == 0
    assert cloud_policy_generate.run(write=False) == 0


def test_providers_are_discovered_from_their_folders():
    assert cloud_policy_generate.discover_providers() == ("azure", "byo", "gcp")


@pytest.mark.parametrize("provider", ["gcp", "azure"])
def test_policy_compute_types_must_match_the_catalog(monkeypatch, provider):
    data, _render = cloud_policy_generate._provider_modules(provider)
    assert cloud_policy_generate._check_catalog(provider, data) == []
    monkeypatch.setattr(data, "COMPUTE_TYPES", data.COMPUTE_TYPES[:1])
    assert "differ from the catalog" in cloud_policy_generate._check_catalog(provider, data)[0]


@pytest.mark.parametrize("provider,old,new", [
    ("gcp", '"display_name": "Launchpad deployer"', '"display_name": "Launchpad $(id) deployer"'),
    ("azure", '"role_name_prefix": "Launchpad Deployer"', '"role_name_prefix": "Launchpad `id` Deployer"'),
    ("byo", '"why": "', '"why": "$HOME '),
])
def test_shell_expansion_characters_in_policy_data_are_refused(tmp_path, monkeypatch, capsys, provider, old, new):
    fake_root = tmp_path / "cloud_providers"
    for name in cloud_policy_generate.PROVIDERS:
        shutil.copytree(cloud_policy_generate.HERE / name, fake_root / name)
    policy = fake_root / provider / "policy.json"
    assert old in policy.read_text()
    policy.write_text(policy.read_text().replace(old, new, 1))
    monkeypatch.setattr(cloud_policy_generate, "HERE", fake_root)
    monkeypatch.setattr(cloud_policy_generate, "PROVIDERS", (provider,))
    monkeypatch.setattr(cloud_policy_generate, "targets", list)

    assert cloud_policy_generate.run(write=True) == 1
    assert cloud_policy_generate.run(write=False) == 1
    assert "unsafe to embed in a shell script" in capsys.readouterr().err


@pytest.mark.parametrize("line", ['NAME="a\\"b"', 'NAME="a\\\\b"', 'NAME="$(id)"', 'NAME="`id`"'])
def test_unsafe_rendered_shell_assignments_are_refused(line):
    path = cloud_policy_generate.REPO_ROOT / "app_scripts" / "x.sh"
    assert cloud_policy_generate._check_script_region(path, "x-policy", f"POLICY_VERSION=1\n{line}")


def test_rendered_script_regions_have_no_unsafe_assignments():
    for path, comment, name, _provider, body_fn in cloud_policy_generate.targets():
        if comment == "#":
            assert cloud_policy_generate._check_script_region(path, name, body_fn()) == []
