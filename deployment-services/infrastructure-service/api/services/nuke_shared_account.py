"""Whether this AWS account still belongs to another Launchpad infrastructure.

Delete everything removes the shared deployment role, policy and Terraform state backend only for the
last infrastructure in an account. Launchpad's own database is not enough to know that: another
Launchpad install (a second deployment of the platform) can trust the same role and keep state in
the same bucket. So the account itself is asked, and anything unreadable counts as shared: the
safe answer to "is something else using this?" is yes.
"""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from urllib.parse import unquote

from api.models.infrastructure import Infrastructure
from api.services.nuke_errors import _raise_if_access_denied
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from api.cloud_providers.aws.teardown.nuke import _NukeContext

logger = logging.getLogger(__name__)

_ROLE_NAME = "LaunchpadDeploymentRole"
_MISSING = ("NoSuchEntity", "NoSuchBucket", "404", "ResourceNotFoundException")


def other_infrastructures(infra: Infrastructure) -> list:
    return list(Infrastructure.objects.filter(code=infra.code).exclude(id=infra.id))


def shared_account_reasons(ctx: _NukeContext) -> list[str]:
    """Why the shared role, policy and state backend must stay; empty when this is the last user."""
    reasons = []
    others = other_infrastructures(ctx.infra)
    if others:
        reasons.append(f"shared with {len(others)} other infrastructure(s) in this AWS account")
    reasons += _trust_policy_reasons(ctx)
    reasons += _state_reasons(ctx)
    return reasons


def _unsure(what: str, error: Exception) -> list[str]:
    logger.warning("Nuke: could not read %s (%s); treating the account as shared", what, error)
    return [f"could not read {what}, so the account is treated as shared"]


def _trust_document(ctx: _NukeContext):
    try:
        role = ctx.boto_client("iam").get_role(RoleName=_ROLE_NAME)["Role"]
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return None, []
        return None, _unsure("the deployment role's trust policy", e)
    doc = role.get("AssumeRolePolicyDocument") or {}
    if isinstance(doc, str):
        try:
            doc = json.loads(unquote(doc))
        except ValueError as e:
            return None, _unsure("the deployment role's trust policy", e)
    return doc, []


def _as_list(value) -> list:
    return value if isinstance(value, list) else [] if value is None else [value]


def _trust_policy_reasons(ctx: _NukeContext) -> list[str]:
    from api.cloud_providers.aws.trust import web_identity_subject

    doc, unreadable = _trust_document(ctx)
    if doc is None:
        return unreadable
    mine = {web_identity_subject(ctx.infra), str(ctx.infra.id)}
    others, unattributed = set(), 0
    statements = doc.get("Statement", [])
    for statement in [statements] if isinstance(statements, dict) else statements:
        condition = (statement.get("Condition") or {}).get("StringEquals") or {}
        identifiers = {str(v) for key, value in condition.items()
                       if key == "sts:ExternalId" or key.endswith(":sub") for v in _as_list(value)}
        if not identifiers and statement.get("Effect") == "Allow":
            unattributed += 1
        others |= identifiers - mine
    reasons = []
    if others:
        reasons.append(f"the role's trust policy still names {len(others)} other infrastructure(s)")
    if unattributed:
        reasons.append("the role's trust policy has a statement that is not bound to one infrastructure")
    return reasons


def _state_reasons(ctx: _NukeContext) -> list[str]:
    from api.services.nuke_state_backend import _own_lock_ids, _state_names

    bucket, table, prefix = _state_names(ctx)
    reasons = []
    try:
        listing = ctx.boto_client("s3").list_objects_v2(Bucket=bucket, Prefix="infra/", Delimiter="/")
        foreign = [p["Prefix"] for p in listing.get("CommonPrefixes", []) if p["Prefix"] != prefix]
        if foreign:
            reasons.append(f"the state bucket still holds state for {len(foreign)} other infrastructure(s)")
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") not in _MISSING:
            reasons += _unsure("the state bucket", e)

    own = set(_own_lock_ids(bucket, prefix))
    try:
        paginator = ctx.boto_client("dynamodb").get_paginator("scan")
        rows = (item["LockID"]["S"] for page in paginator.paginate(TableName=table, ProjectionExpression="LockID")
                for item in page.get("Items", []))
        if any(lock_id not in own for lock_id in rows):
            reasons.append("the lock table still holds locks for other infrastructure(s)")
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") not in _MISSING:
            reasons += _unsure("the lock table", e)
    return reasons
