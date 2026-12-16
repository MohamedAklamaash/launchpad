"""The in-account image builder joins an AWS root only once the infrastructure's applied
policy carries the CodeBuild grants; an older role keeps its current root, unchanged."""
from types import SimpleNamespace

import pytest
from api.cloud_providers.aws.iam_policy import policy_data
from api.cloud_providers.registry import adapter_for

FLOOR = adapter_for("aws").in_account_build_min_policy_version


def _infra(provider="aws", compute_type="ecs_fargate", policy_version=None):
    return SimpleNamespace(cloud_provider=provider, compute_type=compute_type, policy_version=policy_version)


def test_floor_is_a_released_policy_version_that_grants_codebuild_start():
    assert FLOOR is not None and FLOOR <= policy_data.version()
    actions = {
        action
        for statement in policy_data.document("ecs_fargate")["Statement"]
        for action in ([statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])
    }
    assert {"codebuild:CreateProject", "codebuild:StartBuild", "codebuild:BatchGetBuilds"} <= actions


@pytest.mark.parametrize("compute_type", ["ecs_fargate", "eks"])
def test_aws_containers_and_kubernetes_build_in_account_from_the_floor(compute_type):
    adapter = adapter_for("aws")
    assert adapter.builds_in_account(_infra(compute_type=compute_type, policy_version=FLOOR))
    assert adapter.builds_in_account(_infra(compute_type=compute_type, policy_version=FLOOR + 1))


@pytest.mark.parametrize("policy_version", [None, 1, FLOOR - 1])
def test_an_older_role_keeps_its_current_root(policy_version):
    assert not adapter_for("aws").builds_in_account(_infra(policy_version=policy_version))


def test_aws_vm_layout_has_no_builder_module():
    assert not adapter_for("aws").builds_in_account(_infra(compute_type="ec2", policy_version=FLOOR))


def test_providers_without_a_builder_module_never_render_one():
    assert not adapter_for("byo").builds_in_account(_infra("byo", "byo_k8s", policy_version=99))


@pytest.mark.parametrize("provider,compute_type,floor", [("gcp", "cloud_run", 5), ("azure", "container_apps", 1)])
def test_layout_providers_build_in_account_from_the_policy_version_that_grants_it(provider, compute_type, floor):
    adapter = adapter_for(provider)
    assert adapter.builds_in_account(_infra(provider, compute_type, policy_version=floor))
    assert not adapter.builds_in_account(_infra(provider, compute_type, policy_version=floor - 1))
    assert not adapter.builds_in_account(_infra(provider, compute_type, policy_version=None))
