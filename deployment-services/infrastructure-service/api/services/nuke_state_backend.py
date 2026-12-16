from __future__ import annotations

from typing import TYPE_CHECKING

from api.models.infrastructure import Infrastructure
from api.services.nuke_errors import _raise_if_access_denied
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from api.cloud_providers.aws.teardown.nuke import _NukeContext


def _other_infras_same_account(infra: Infrastructure):
    return list(Infrastructure.objects.filter(code=infra.code).exclude(id=infra.id))


def _manage_state_backend(ctx: _NukeContext) -> dict:
    if ctx.mock:
        return {"mock": True}

    others = _other_infras_same_account(ctx.infra)
    if others:
        return {
            "action": "kept",
            "reason": f"shared with {len(others)} other infrastructure(s) in this AWS account",
            "own_state": _delete_own_state(ctx),
        }
    return _delete_state_backend(ctx)


def _state_names(ctx: _NukeContext) -> tuple[str, str, str]:
    bucket = f"launchpad-tf-state-{ctx.account_id}-{ctx.region}"
    table = f"launchpad-tf-locks-{ctx.account_id}-{ctx.region}"
    return bucket, table, f"infra/{ctx.infra.id}/"


def _own_lock_ids(bucket: str, prefix: str) -> list:
    state_path = f"{bucket}/{prefix}terraform.tfstate"
    return [state_path, f"{state_path}-md5"]


def _delete_own_state(ctx: _NukeContext) -> dict:
    bucket, table, prefix = _state_names(ctx)
    s3 = ctx.boto_client("s3")
    try:
        versions_deleted = _empty_bucket(s3, bucket, prefix=prefix)
    except ClientError as e:
        _raise_if_access_denied(e)
        raise

    dynamodb = ctx.boto_client("dynamodb")
    for lock_id in _own_lock_ids(bucket, prefix):
        try:
            dynamodb.delete_item(TableName=table, Key={"LockID": {"S": lock_id}})
        except ClientError as e:
            _raise_if_access_denied(e)
            if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
    return {"state_versions_deleted": versions_deleted, "lock_rows_deleted": True}


def _delete_state_backend(ctx: _NukeContext) -> dict:
    bucket = f"launchpad-tf-state-{ctx.account_id}-{ctx.region}"
    table = f"launchpad-tf-locks-{ctx.account_id}-{ctx.region}"
    result = {"bucket": bucket, "table": table}

    s3 = ctx.boto_client("s3")
    try:
        _empty_bucket(s3, bucket)
        s3.delete_bucket(Bucket=bucket)
        result["bucket_deleted"] = True
    except ClientError as e:
        _raise_if_access_denied(e)
        code = e.response.get("Error", {}).get("Code", "")
        result["bucket_deleted"] = code in ("NoSuchBucket", "404")
        if not result["bucket_deleted"]:
            raise

    dynamodb = ctx.boto_client("dynamodb")
    try:
        dynamodb.delete_table(TableName=table)
        result["table_deleted"] = True
    except ClientError as e:
        _raise_if_access_denied(e)
        code = e.response.get("Error", {}).get("Code", "")
        result["table_deleted"] = code == "ResourceNotFoundException"
        if not result["table_deleted"]:
            raise

    return result


def _empty_bucket(s3, bucket: str, prefix: str = "") -> int:
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchBucket"):
            return 0
        raise

    deleted = 0
    paginator = s3.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        to_delete = [
            {"Key": v["Key"], "VersionId": v["VersionId"]}
            for v in page.get("Versions", []) + page.get("DeleteMarkers", [])
        ]
        if to_delete:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": to_delete})
            deleted += len(to_delete)
    return deleted
