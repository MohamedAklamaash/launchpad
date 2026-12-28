import json
import shutil

import pytest
from api.cloud_providers import cloud_policy_generate
from api.cloud_providers.azure import policy_data as azure
from api.cloud_providers.byo import policy_data as byo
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
                    "roles/secretmanager.secretAccessor"} & set(roles)
        # Secret Manager only for the lp-* secrets Terraform creates, never unconditioned.
        conditions = gcp.deployer_role_conditions(compute_type)
        for secret_role in ("roles/secretmanager.admin", "roles/secretmanager.secretAccessor"):
            if secret_role in roles or secret_role in gcp.runtime_project_roles(compute_type):
                assert "startsWith('lp-')" in conditions[secret_role]["expression"]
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
    v5 the in-account builder, v7 the discovery viewer roles, v8 the VPC reads: each infrastructure must re-run the setup
    command to get them."""
    for compute_type in gcp.COMPUTE_TYPES:
        assert gcp.required_version_for(compute_type) == gcp.current_version() == 8
        assert "roles/cloudbuild.builds.editor" in gcp.deployer_project_roles(compute_type)
        assert "roles/iam.workloadIdentityPoolViewer" in gcp.deployer_project_roles(compute_type)
        assert {"sts.googleapis.com", "iamcredentials.googleapis.com"} <= set(gcp.apis())
    assert gcp.custom_roles("cloud_run") == {}
    assert set(gcp.deployer_role_conditions("cloud_run")) == {"roles/secretmanager.admin", "roles/secretmanager.secretAccessor"}


def test_gcp_v7_discovery_uses_predefined_viewer_roles_on_every_compute_type():
    """The inventory must list GKE clusters and Cloud Run services whatever the infrastructure's own
    compute type is, through read-only predefined roles; every declared read names a role the deployer
    holds, and no read relies on a role that is not granted."""
    discovery = gcp.discovery()
    assert discovery["scope"] == "project"
    viewer_roles = {"roles/container.clusterViewer", "roles/run.viewer"}
    for compute_type in gcp.COMPUTE_TYPES:
        roles = set(gcp.deployer_project_roles(compute_type))
        assert viewer_roles <= roles
        assert {read["role"] for read in discovery["reads"]} <= roles
        assert gcp.document(compute_type)["discovery"] == discovery
    assert {read["service"] for read in discovery["reads"]} == {
        "networks", "gke", "cloud_run", "cloud_sql", "memorystore", "load_balancers"}
    for read in discovery["reads"]:
        assert read["calls"] and all(call.rsplit(".", 1)[-1] in {"list", "aggregatedList"} for call in read["calls"])
    assert "roles/secretmanager.secretAccessor" not in gcp.deployer_project_roles("cloud_run")


def test_gcp_compute_roles_stay_with_their_compute_type():
    assert "roles/container.admin" in gcp.deployer_project_roles("gke_autopilot")
    assert "roles/container.admin" not in gcp.deployer_project_roles("cloud_run")
    assert "roles/run.admin" in gcp.deployer_project_roles("cloud_run")
    assert "roles/run.admin" not in gcp.deployer_project_roles("gke_autopilot")


ACR_PULL = "7f951dda-4ed3-4680-a7ca-43fe172d538d"
NETWORK_CONTRIBUTOR = "4d97b98b-1d4f-4787-a291-c67834d212e7"


def test_azure_role_can_assign_only_acrpull_and_network_contributor_and_reads_no_secrets():
    for compute_type in azure.COMPUTE_TYPES:
        actions = azure.actions(compute_type)
        assert not [a for a in actions if a.startswith("*")]
        assert [a for a in actions if a.startswith("Microsoft.Authorization")] == [
            "Microsoft.Authorization/roleAssignments/delete", "Microsoft.Authorization/roleAssignments/read",
            "Microsoft.Authorization/roleAssignments/write"], "no roleDefinitions, no elevateAccess, no locks"
        assert [a for a in actions if a.startswith("Microsoft.KeyVault")] == ["Microsoft.KeyVault/vaults/*"]
        doc = azure.document(compute_type)
        assert doc["AssignableScopes"] == [azure.SCOPE_PLACEHOLDER] and doc["NotDataActions"] == []
        assert not [a for a in doc["DataActions"] if a.startswith("Microsoft.KeyVault")], "no Key Vault data plane"
        assert "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/*" in doc["DataActions"]
    condition = azure.role_assignment_condition()
    assert {r["id"] for r in azure.assignable_roles()} == {ACR_PULL, NETWORK_CONTRIBUTOR}
    for action, source in (("write", "@Request"), ("delete", "@Resource")):
        assert f"!(ActionMatches{{'Microsoft.Authorization/roleAssignments/{action}'}})" in condition
        assert f"{source}[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals " \
               f"{{{ACR_PULL}, {NETWORK_CONTRIBUTOR}}}" in condition
    assert "8e3af657-a8ff-443c-a75c-2fe8c4bcb635" not in condition, "Owner is never assignable"


def test_azure_v4_discovery_reads_are_plain_read_actions_in_every_compute_type():
    """The inventory lists AKS clusters, Container Apps, databases and load balancers in the resource
    group whatever the infrastructure's own compute type is, through /read actions only: no credential
    listing, no secret listing, nothing at subscription scope."""
    discovery = azure.discovery()
    assert discovery["scope"] == "resource_group"
    reads = {
        "Microsoft.ContainerService/managedClusters/read", "Microsoft.ContainerService/managedClusters/agentPools/read",
        "Microsoft.App/managedEnvironments/read", "Microsoft.App/containerApps/read",
        "Microsoft.Network/loadBalancers/read", "Microsoft.Network/applicationGateways/read",
        "Microsoft.Network/virtualNetworks/read", "Microsoft.Network/networkSecurityGroups/read", "Microsoft.Network/publicIPAddresses/read",
        "Microsoft.Resources/subscriptions/resourceGroups/resources/read",
    }
    for compute_type in azure.COMPUTE_TYPES:
        actions = set(azure.actions(compute_type))
        assert reads <= actions
        assert not [a for a in actions if a.lower().endswith(
            ("listclusterusercredential/action", "listclusteradmincredential/action", "listsecrets/action"))]
        for action in azure.discovery_actions():
            assert action in actions, action
    assert {read["service"] for read in discovery["reads"]} == {"networks", "aks", "container_apps", "databases", "load_balancers", "resources"}
    assert azure.required_version_for("container_apps") == azure.current_version() == 5
    assert "Microsoft.Resources/subscriptions/resources/read" not in azure.actions("aks"), "no subscription-wide listing"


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


def test_byo_v3_discovery_cluster_role_is_read_only_optional_and_outside_the_probed_rules():
    """The optional launchpad-discovery ClusterRole may only get and list, never touches Secrets,
    ConfigMaps, exec or logs, and is not part of rules(): cluster.probe() checks rules() against the
    namespace Role and must not report cluster-wide reads as missing for customers who never opted in."""
    from api.cloud_providers.byo import cluster

    rules = byo.discovery_rules()
    assert rules and all(set(rule["verbs"]) <= {"get", "list"} for rule in rules)
    resources = {r for rule in rules for r in rule["resources"]}
    assert not resources & {"secrets", "configmaps", "pods", "pods/exec", "pods/log", "pods/portforward",
                            "roles", "rolebindings", "clusterroles", "clusterrolebindings", "serviceaccounts"}
    assert {"nodes", "namespaces", "deployments", "ingresses", "persistentvolumes"} <= resources
    assert byo.required_version_for("byo_k8s") == byo.current_version() == 4
    assert byo.names()["cluster_role"] == "launchpad-discovery"
    probed = {(group, resource) for group, resource, _verb, _sub, _name in cluster.required_checks(byo)}
    assert ("", "nodes") not in probed and ("", "namespaces") not in probed
    assert byo.document("byo_k8s")["discovery"] == byo.discovery()
    for rule in byo.rules():
        assert "nodes" not in rule["resources"]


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
