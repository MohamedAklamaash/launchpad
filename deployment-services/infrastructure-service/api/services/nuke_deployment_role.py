from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING
from urllib.parse import quote

from api.models.infrastructure import Infrastructure
from api.services.cfn_onboarding import CFN_STACK_REGION
from api.services.nuke_errors import _raise_if_access_denied
from api.services.nuke_shared_account import shared_account_reasons
from api.services.nuke_state_backend import _other_infras_same_account
from botocore.exceptions import ClientError
from shared.enums.orchestrator import OnboardingMethod

if TYPE_CHECKING:
    from api.cloud_providers.aws.teardown.nuke import _NukeContext


_ROLE_NAME = "LaunchpadDeploymentRole"
_POLICY_NAME = "LaunchpadDeploymentPolicy"
_CFN_NO_UPDATES_MESSAGE = "No updates are to be performed"
_CFN_UPDATE_TERMINAL_STATUSES = {"UPDATE_COMPLETE", "UPDATE_FAILED", "UPDATE_ROLLBACK_COMPLETE", "UPDATE_ROLLBACK_FAILED"}
_CFN_POLL_INTERVAL_SECONDS = 5
_CFN_POLL_MAX_ATTEMPTS = 60


def _manage_deployment_role(ctx: _NukeContext) -> dict:
    if ctx.mock:
        return {"mock": True}

    others = _other_infras_same_account(ctx.infra)
    reasons = shared_account_reasons(ctx)
    if ctx.infra.onboarding_method == OnboardingMethod.CLOUDFORMATION:
        if others:
            result = {"action": "kept", "reason": f"shared with {len(others)} other infrastructure(s)"}
            result.update(_update_cfn_stack_external_ids(ctx))
            return result
        if reasons:
            return {"action": "kept", "reason": "; ".join(reasons), "stack_updated": False}
        return _cfn_last_infra_detail(ctx.infra)

    if reasons:
        result = {"action": "kept", "reason": "; ".join(reasons)}
        result.update(_remove_external_id_from_trust(ctx, ctx.infra, str(ctx.infra.id)))
        return result
    return _delete_deployment_role_and_policy(ctx)


def _cfn_console_url(infra: Infrastructure) -> str:
    if infra.cfn_stack_name:
        return (
            f"https://{CFN_STACK_REGION}.console.aws.amazon.com/cloudformation/home"
            f"?region={CFN_STACK_REGION}#/stacks/stackinfo?stackId={quote(infra.cfn_stack_name, safe='')}"
        )
    return f"https://console.aws.amazon.com/iamv2/home#/roles/details/{_ROLE_NAME}"


def _cfn_last_infra_detail(infra: Infrastructure) -> dict:
    return {"action": "customer_delete_required", "console_url": _cfn_console_url(infra)}


def _current_cfn_stack_parameters(cfn, stack_name: str) -> list:
    stacks = cfn.describe_stacks(StackName=stack_name)["Stacks"]
    if not stacks:
        raise RuntimeError(f"CFN stack {stack_name} not found")
    return stacks[0].get("Parameters", [])


def _poll_cfn_stack_to_terminal(cfn, stack_name: str) -> str:
    for _ in range(_CFN_POLL_MAX_ATTEMPTS):
        stacks = cfn.describe_stacks(StackName=stack_name)["Stacks"]
        if not stacks:
            raise RuntimeError(f"CFN stack {stack_name} disappeared while polling")
        status = stacks[0]["StackStatus"]
        if status in _CFN_UPDATE_TERMINAL_STATUSES:
            return status
        time.sleep(_CFN_POLL_INTERVAL_SECONDS)
    raise RuntimeError(f"CFN stack {stack_name} did not reach a terminal status after {_CFN_POLL_MAX_ATTEMPTS} polls")


def _update_cfn_stack_external_ids(ctx: _NukeContext) -> dict:
    infra = ctx.infra
    stack_name = infra.cfn_stack_name
    if not stack_name:
        raise RuntimeError(f"infrastructure {infra.id} has no cfn_stack_name; cannot update the shared stack")

    cfn = ctx.cfn_client()
    current_params = _current_cfn_stack_parameters(cfn, stack_name)

    external_ids = []
    other_params = []
    for param in current_params:
        key = param.get("ParameterKey")
        if key == "ExternalIds":
            raw = param.get("ParameterValue", "")
            external_ids = [v for v in raw.split(",") if v]
        else:
            other_params.append({"ParameterKey": key, "UsePreviousValue": True})

    remaining = [eid for eid in external_ids if eid != str(infra.id)]
    if not remaining:
        raise RuntimeError(
            f"removing {infra.id} from stack {stack_name} would leave ExternalIds empty"
        )

    try:
        cfn.update_stack(
            StackName=stack_name,
            UsePreviousTemplate=True,
            Parameters=[
                {"ParameterKey": "ExternalIds", "ParameterValue": ",".join(remaining)},
                *other_params,
            ],
            Capabilities=["CAPABILITY_NAMED_IAM"],
        )
    except ClientError as e:
        _raise_if_access_denied(e)
        message = e.response.get("Error", {}).get("Message", "")
        if _CFN_NO_UPDATES_MESSAGE in message:
            return {"stack_updated": False, "reason": "no updates to be performed"}
        raise

    status = _poll_cfn_stack_to_terminal(cfn, stack_name)
    if status != "UPDATE_COMPLETE":
        raise RuntimeError(f"CFN stack {stack_name} update ended in {status}")
    return {"stack_updated": True}


def _remove_external_id_from_trust(ctx: _NukeContext, infra: Infrastructure, external_id: str) -> dict:
    iam = ctx.boto_client("iam")
    try:
        role = iam.get_role(RoleName=_ROLE_NAME)["Role"]
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return {"trust_updated": False, "reason": "role not found"}
        raise

    from api.cloud_providers.aws.trust import web_identity_subject

    doc = role["AssumeRolePolicyDocument"]
    if isinstance(doc, str):
        from urllib.parse import unquote

        doc = json.loads(unquote(doc))
    subject = web_identity_subject(infra)
    changed = False
    emptied_keyless = []
    for statement in doc.get("Statement", []):
        condition = statement.get("Condition", {}).get("StringEquals", {})
        external_ids = condition.get("sts:ExternalId")
        if isinstance(external_ids, list) and external_id in external_ids:
            external_ids.remove(external_id)
            changed = True
        elif external_ids == external_id:
            condition["sts:ExternalId"] = []
            changed = True
        # Keyless binding: this infrastructure's token subject (infra:<id>) under "<issuer host>:sub".
        for key in [k for k in condition if k.endswith(":sub")]:
            subjects = condition[key] if isinstance(condition[key], list) else [condition[key]]
            if subject in subjects:
                condition[key] = [x for x in subjects if x != subject]
                changed = True
                if not condition[key]:
                    emptied_keyless.append(statement)
    if emptied_keyless and len(emptied_keyless) < len(doc.get("Statement", [])):
        doc["Statement"] = [st for st in doc["Statement"] if st not in emptied_keyless]

    if not changed:
        return {"trust_updated": False, "reason": "external id not present"}
    iam.update_assume_role_policy(RoleName=_ROLE_NAME, PolicyDocument=json.dumps(doc))
    return {"trust_updated": True}


def _delete_deployment_role_and_policy(ctx: _NukeContext) -> dict:
    iam = ctx.boto_client("iam")
    try:
        attached = iam.list_attached_role_policies(RoleName=_ROLE_NAME)["AttachedPolicies"]
        inline = iam.list_role_policies(RoleName=_ROLE_NAME)["PolicyNames"]
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return {"action": "deleted", "reason": "role already absent"}
        raise

    unexpected = inline or any(_POLICY_NAME not in p["PolicyArn"] for p in attached)
    if unexpected:
        return {
            "action": "kept",
            "reason": "role has unexpected attached/inline policies beyond LaunchpadDeploymentPolicy — not removed",
        }

    for policy in attached:
        policy_arn = policy["PolicyArn"]
        iam.detach_role_policy(RoleName=_ROLE_NAME, PolicyArn=policy_arn)
        _delete_managed_policy(iam, policy_arn)

    iam.delete_role(RoleName=_ROLE_NAME)
    return {"action": "deleted", **_delete_unused_oidc_provider(iam, ctx.infra)}


_SCRIPT_TAG = ("launchpad:managed-by", "create_aws_role.sh")


def _delete_unused_oidc_provider(iam, infra) -> dict:
    """After the last Launchpad role in the account is gone, its IAM OIDC provider for Launchpad's
    issuer is a leftover trust anchor. Deleted only when create_aws_role.sh created it (its tag) and
    no remaining role's trust policy names it; a customer's own provider is never touched."""
    from api.services import oidc_issuer

    try:
        host = oidc_issuer.issuer_host() if oidc_issuer.configured() else None
    except oidc_issuer.OidcIssuerError:
        host = None
    if host is None:
        return {}
    arn = f"arn:aws:iam::{infra.code}:oidc-provider/{host}"
    try:
        provider = iam.get_open_id_connect_provider(OpenIDConnectProviderArn=arn)
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return {"oidc_provider": "absent"}
        raise
    tags = {t.get("Key"): t.get("Value") for t in provider.get("Tags", []) or []}
    if tags.get(_SCRIPT_TAG[0]) != _SCRIPT_TAG[1]:
        return {"oidc_provider": "kept", "oidc_provider_reason": "not created by create_aws_role.sh"}
    for page in iam.get_paginator("list_roles").paginate():
        for role in page.get("Roles", []):
            if arn in json.dumps(role.get("AssumeRolePolicyDocument") or {}):
                return {"oidc_provider": "kept", "oidc_provider_reason": f"still trusted by role {role.get('RoleName')}"}
    iam.delete_open_id_connect_provider(OpenIDConnectProviderArn=arn)
    return {"oidc_provider": "deleted"}


def _delete_managed_policy(iam, policy_arn: str) -> None:
    versions = iam.list_policy_versions(PolicyArn=policy_arn)["Versions"]
    for version in versions:
        if not version["IsDefaultVersion"]:
            iam.delete_policy_version(PolicyArn=policy_arn, VersionId=version["VersionId"])
    iam.delete_policy(PolicyArn=policy_arn)
