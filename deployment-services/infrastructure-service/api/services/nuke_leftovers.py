from __future__ import annotations

import re
from typing import TYPE_CHECKING

from api.services.nuke_errors import _raise_if_access_denied
from botocore.exceptions import ClientError
from shared.aws.cost_tags import TAG_INFRA_KEY

if TYPE_CHECKING:
    from api.cloud_providers.aws.teardown.nuke import _NukeContext


def _codebuild_project_name(infra_id: str) -> str:
    return re.sub(r'[^a-zA-Z0-9\-_]', '', f"launchpad-build-{infra_id}")


def _codebuild_role_name(infra_id: str) -> str:
    return f"launchpad-codebuild-role-{infra_id}"


def _delete_tagged_task_definitions(ctx: _NukeContext) -> list:
    tagging = ctx.boto_client("resourcegroupstaggingapi")
    arns = []
    paginator = tagging.get_paginator("get_resources")
    for page in paginator.paginate(
        TagFilters=[{"Key": TAG_INFRA_KEY, "Values": [str(ctx.infra.id)]}],
        ResourceTypeFilters=["ecs:task-definition"],
    ):
        arns.extend(r["ResourceARN"] for r in page.get("ResourceTagMappingList", []))
    if not arns:
        return []

    ecs = ctx.boto_client("ecs")
    for arn in arns:
        try:
            ecs.deregister_task_definition(taskDefinition=arn)
        except ClientError as e:
            _raise_if_access_denied(e)
            if e.response.get("Error", {}).get("Code") not in ("ClientException", "InvalidParameterException"):
                raise
    for start in range(0, len(arns), 10):
        ecs.delete_task_definitions(taskDefinitions=arns[start:start + 10])
    return arns


_EKS_CONTAINER_INSIGHTS_GROUPS = ("application", "dataplane", "host", "performance")


def _cluster_log_group_names(ctx: _NukeContext) -> list:
    env = ctx.infra.environments.first()
    cluster_arn = getattr(env, "cluster_arn", None) or ""
    name = cluster_arn.rsplit("/", 1)[-1]
    if not name:
        return []
    return [
        f"/aws/eks/{name}/cluster",
        f"/aws/ecs/containerinsights/{name}/performance",
        *(f"/aws/containerinsights/{name}/{kind}" for kind in _EKS_CONTAINER_INSIGHTS_GROUPS),
    ]


def _delete_cluster_log_groups(ctx: _NukeContext) -> list:
    logs = ctx.boto_client("logs")
    deleted = []
    for name in _cluster_log_group_names(ctx):
        try:
            logs.delete_log_group(logGroupName=name)
            deleted.append(name)
        except ClientError as e:
            _raise_if_access_denied(e)
            if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
    return deleted


def _delete_codebuild_resources(ctx: _NukeContext, infra_id: str) -> dict:
    project_name = _codebuild_project_name(infra_id)
    role_name = _codebuild_role_name(infra_id)
    result = {"project": project_name, "role": role_name}

    codebuild = ctx.boto_client("codebuild")
    try:
        codebuild.delete_project(name=project_name)
        result["project_deleted"] = True
    except ClientError as e:
        _raise_if_access_denied(e)
        code = e.response.get("Error", {}).get("Code", "")
        result["project_deleted"] = code in ("ResourceNotFoundException",)
        if not result["project_deleted"]:
            raise

    logs = ctx.boto_client("logs")
    log_group = f"/aws/codebuild/{project_name}"
    try:
        logs.delete_log_group(logGroupName=log_group)
        result["log_group_deleted"] = True
    except ClientError as e:
        _raise_if_access_denied(e)
        code = e.response.get("Error", {}).get("Code", "")
        result["log_group_deleted"] = code in ("ResourceNotFoundException",)
        if not result["log_group_deleted"]:
            raise

    iam = ctx.boto_client("iam")
    result["role_deleted"] = _delete_codebuild_role(iam, role_name)
    return result


def _delete_codebuild_role(iam, role_name: str) -> bool:
    try:
        attached = iam.list_attached_role_policies(RoleName=role_name)["AttachedPolicies"]
        inline = iam.list_role_policies(RoleName=role_name)["PolicyNames"]
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return True
        raise

    expected = {
        "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPowerUser",
        "arn:aws:iam::aws:policy/CloudWatchLogsFullAccess",
    }
    actual = {p["PolicyArn"] for p in attached}
    if inline or not actual.issubset(expected):
        return False

    for policy in attached:
        iam.detach_role_policy(RoleName=role_name, PolicyArn=policy["PolicyArn"])
    iam.delete_role(RoleName=role_name)
    return True


def _delete_app_log_groups(ctx: _NukeContext) -> list:
    apps_detail = (ctx.run.step("apps") or {}).get("detail") or {}
    names = apps_detail.get("log_groups") or []
    if not names:
        return []
    logs = ctx.boto_client("logs")
    deleted = []
    for name in names:
        try:
            logs.delete_log_group(logGroupName=name)
            deleted.append(name)
        except ClientError as e:
            _raise_if_access_denied(e)
            if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
    return deleted
