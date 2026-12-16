import fnmatch
import json
from dataclasses import dataclass, field
from urllib.parse import unquote

from botocore.exceptions import ClientError

from . import policy_data

ROLE_NAME = "LaunchpadDeploymentRole"
POLICY_NAME = "LaunchpadDeploymentPolicy"

COMPUTE_TYPES_TAG_KEY = "launchpad:compute-types"

_ASSUME_ROLE_ACTION = "sts:assumerole"


def _decode_policy_document(document) -> dict:
    if isinstance(document, str):
        return json.loads(unquote(document))
    return document


def _as_list(value) -> list:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _statements_of(document: dict) -> list[dict]:
    statements = document.get("Statement", [])
    return [statements] if isinstance(statements, dict) else list(statements)


def _wildcard_match(pattern: str, value: str) -> bool:
    return fnmatch.fnmatchcase(value.lower(), pattern.lower())


def _grants_role_assumption(action: str) -> bool:
    lowered = action.lower()
    return _wildcard_match(action, _ASSUME_ROLE_ACTION) or fnmatch.fnmatchcase(lowered, "sts:assumerole*")


def _is_open_ended(statement: dict) -> bool:
    return "NotAction" in statement or "NotResource" in statement


def _open_ended_row(statement: dict) -> tuple[tuple, dict]:
    effect = statement.get("Effect")
    action_key = "Action" if "Action" in statement else "NotAction"
    resource_key = "Resource" if "Resource" in statement else "NotResource"
    action_values = sorted(_as_list(statement.get(action_key)))
    resource_values = sorted(_as_list(statement.get(resource_key)))
    condition = statement.get("Condition")
    condition_json = json.dumps(condition, sort_keys=True) if condition else None

    key = (
        "open_ended",
        effect,
        action_key,
        tuple(a.lower() for a in action_values),
        resource_key,
        tuple(resource_values),
        condition_json,
    )
    row = {
        "effect": effect,
        "grants_all_except": True,
        action_key.lower(): action_values,
        resource_key.lower(): resource_values,
    }
    if condition:
        row["condition"] = condition
    return key, row


def _expand_statement_grants(statement: dict) -> dict[tuple, dict]:
    if _is_open_ended(statement):
        key, row = _open_ended_row(statement)
        return {key: row}

    action_key = "Action" if "Action" in statement else "NotAction"
    resource_key = "Resource" if "Resource" in statement else "NotResource"
    effect = statement.get("Effect")
    actions = _as_list(statement.get(action_key))
    resources = tuple(sorted(_as_list(statement.get(resource_key))))
    condition = statement.get("Condition")
    condition_json = json.dumps(condition, sort_keys=True) if condition else None

    rows = {}
    for action in actions:
        key = ("action", effect, action_key, action.lower(), resource_key, resources, condition_json)
        row = {"effect": effect, action_key.lower(): action, resource_key.lower(): list(resources)}
        if condition:
            row["condition"] = condition
        rows[key] = row
    return rows


@dataclass
class PolicyDiff:
    available: bool
    reason: str | None = None
    missing_allows: list[dict] = field(default_factory=list)
    missing_denies: list[dict] = field(default_factory=list)
    extra_allows: list[dict] = field(default_factory=list)
    extra_denies: list[dict] = field(default_factory=list)
    other_policies: dict | None = None
    identical: bool = False
    expected_compute_types: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "available": self.available,
            "reason": self.reason,
            "missing_allows": self.missing_allows,
            "missing_denies": self.missing_denies,
            "extra_allows": self.extra_allows,
            "extra_denies": self.extra_denies,
            "other_policies": self.other_policies,
            "identical": self.identical,
            "expected_compute_types": self.expected_compute_types,
        }


@dataclass
class TrustPolicyDiff:
    available: bool
    reason: str | None = None
    principal_matches: bool = False
    external_id_present: bool = False
    external_id_matches: bool = False
    extra_statements: list[dict] = field(default_factory=list)
    identical: bool = False
    sibling_external_ids: int = 0
    # web_identity: the binding is the token subject (infra:<id>) instead of the ExternalId; the
    # external_id_* fields then describe the subject condition, and problems says what is wrong.
    trust_mode: str = "external_id"
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "trust_mode": self.trust_mode,
            "problems": self.problems,
            "available": self.available,
            "reason": self.reason,
            "principal_matches": self.principal_matches,
            "external_id_present": self.external_id_present,
            "external_id_matches": self.external_id_matches,
            "extra_statements": self.extra_statements,
            "identical": self.identical,
            "sibling_external_ids": self.sibling_external_ids,
        }


@dataclass
class LiveDriftReport:
    policy: PolicyDiff
    trust_policy: TrustPolicyDiff

    def to_dict(self) -> dict:
        return {"policy": self.policy.to_dict(), "trust_policy": self.trust_policy.to_dict()}


def _client_error_reason(exc: ClientError, operation: str) -> str:
    code = exc.response.get("Error", {}).get("Code", "Unknown")
    return f"{operation} failed: {code}"


def _other_policies(iam, attached: list[dict]) -> dict | None:
    other_attached_arns = [p["PolicyArn"] for p in attached if p.get("PolicyName") != POLICY_NAME]
    inline_policy_names = iam.list_role_policies(RoleName=ROLE_NAME)["PolicyNames"]
    if not other_attached_arns and not inline_policy_names:
        return None
    return {"attached": other_attached_arns, "inline": list(inline_policy_names)}


def _known_compute_types() -> set[str]:
    return {policy_data.DEFAULT_COMPUTE_TYPE} | set(policy_data.compute_type_statements().keys())


def _served_compute_types(iam, infra) -> set[str]:
    served = {infra.compute_type}
    try:
        tags = iam.list_role_tags(RoleName=ROLE_NAME)["Tags"]
    except ClientError:
        return served

    tag_value = next((t.get("Value") for t in tags if t.get("Key") == COMPUTE_TYPES_TAG_KEY), None)
    if not tag_value:
        return served

    known = _known_compute_types()
    served |= {t for t in tag_value.split("+") if t in known}
    return served


def _expected_policy_document(served_types: set[str]) -> dict:
    statement_list = policy_data.statements()
    extras = policy_data.compute_type_statements()
    seen = {json.dumps(s, sort_keys=True) for s in statement_list}
    for compute_type in sorted(served_types):
        for statement in extras.get(compute_type, []):
            key = json.dumps(statement, sort_keys=True)
            if key not in seen:
                seen.add(key)
                statement_list.append(statement)
    return {"Version": policy_data.IAM_POLICY_LANGUAGE_VERSION, "Statement": statement_list}


def _diff_managed_policy(iam, infra) -> PolicyDiff:
    try:
        attached = iam.list_attached_role_policies(RoleName=ROLE_NAME)["AttachedPolicies"]
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return PolicyDiff(available=False, reason="role_missing")
        return PolicyDiff(available=False, reason=_client_error_reason(e, "ListAttachedRolePolicies"))

    try:
        other_policies = _other_policies(iam, attached)
    except ClientError as e:
        return PolicyDiff(available=False, reason=_client_error_reason(e, "ListRolePolicies"))

    match = next((p for p in attached if p.get("PolicyName") == POLICY_NAME), None)
    if match is None:
        return PolicyDiff(available=False, reason="policy_not_attached", other_policies=other_policies)

    try:
        policy = iam.get_policy(PolicyArn=match["PolicyArn"])["Policy"]
        version = iam.get_policy_version(
            PolicyArn=match["PolicyArn"], VersionId=policy["DefaultVersionId"]
        )["PolicyVersion"]
    except ClientError as e:
        return PolicyDiff(available=False, reason=_client_error_reason(e, "GetPolicyVersion"), other_policies=other_policies)

    live_doc = _decode_policy_document(version["Document"])
    served_types = _served_compute_types(iam, infra)
    expected_json = json.dumps(_expected_policy_document(served_types)).replace(
        policy_data.ACCOUNT_ID_PLACEHOLDER, str(infra.code)
    )
    expected_doc = json.loads(expected_json)

    expected_rows: dict[tuple, dict] = {}
    for statement in _statements_of(expected_doc):
        expected_rows.update(_expand_statement_grants(statement))
    live_rows: dict[tuple, dict] = {}
    for statement in _statements_of(live_doc):
        live_rows.update(_expand_statement_grants(statement))

    missing_keys = sorted(set(expected_rows) - set(live_rows), key=str)
    extra_keys = sorted(set(live_rows) - set(expected_rows), key=str)

    missing_allows = [expected_rows[k] for k in missing_keys if expected_rows[k]["effect"] == "Allow"]
    missing_denies = [expected_rows[k] for k in missing_keys if expected_rows[k]["effect"] == "Deny"]
    extra_allows = [live_rows[k] for k in extra_keys if live_rows[k]["effect"] == "Allow"]
    extra_denies = [live_rows[k] for k in extra_keys if live_rows[k]["effect"] == "Deny"]

    return PolicyDiff(
        available=True,
        missing_allows=missing_allows,
        missing_denies=missing_denies,
        extra_allows=extra_allows,
        extra_denies=extra_denies,
        other_policies=other_policies,
        identical=not missing_keys and not extra_keys and other_policies is None,
        expected_compute_types=sorted(served_types),
    )


def _statement_covers_assume_role(statement: dict) -> bool:
    if statement.get("Effect") != "Allow":
        return False
    if "NotAction" in statement:
        not_actions = _as_list(statement.get("NotAction"))
        return not any(_grants_role_assumption(a) for a in not_actions)
    actions = _as_list(statement.get("Action"))
    return any(_grants_role_assumption(a) for a in actions)


def _is_narrow_assume_role_statement(statement: dict, platform_principal_arn: str) -> bool:
    if "NotAction" in statement or "NotPrincipal" in statement:
        return False
    actions = _as_list(statement.get("Action"))
    if len(actions) != 1 or actions[0].lower() != _ASSUME_ROLE_ACTION:
        return False
    principal = statement.get("Principal")
    if not isinstance(principal, dict) or set(principal.keys()) != {"AWS"}:
        return False
    return _as_list(principal.get("AWS")) == [platform_principal_arn]


def _external_ids_from_statement(statement: dict) -> list[str]:
    condition = statement.get("Condition") or {}
    return _as_list((condition.get("StringEquals") or {}).get("sts:ExternalId"))


def _summarize_trust_statement(statement: dict) -> dict:
    return {k: v for k, v in statement.items() if k in ("Effect", "Action", "NotAction", "Principal", "NotPrincipal", "Condition")}


def _launchpad_keyless_host():
    from api.services import oidc_issuer

    try:
        return oidc_issuer.issuer_host() if oidc_issuer.configured() else None
    except oidc_issuer.OidcIssuerError:
        return None


def _is_launchpad_keyless_statement(statement: dict, host) -> bool:
    """A statement trusting Launchpad's own issuer, pinned to exact infra subjects: Launchpad's
    keyless binding for this or a sibling infrastructure, so never drift."""
    if not host or "NotAction" in statement or "NotPrincipal" in statement:
        return False
    principal = statement.get("Principal")
    if not isinstance(principal, dict) or set(principal) != {"Federated"}:
        return False
    if _as_list(statement.get("Action")) != ["sts:AssumeRoleWithWebIdentity"]:
        return False
    if not all(str(p).endswith(f":oidc-provider/{host}") for p in _as_list(principal.get("Federated"))):
        return False
    equals = (statement.get("Condition") or {}).get("StringEquals") or {}
    subjects = _as_list(equals.get(f"{host}:sub"))
    return set(statement.get("Condition") or {}) == {"StringEquals"} and bool(subjects) \
        and all(str(sub).startswith("infra:") and not any(c in str(sub) for c in "*?$") for sub in subjects)


def _role_trust_statements(iam):
    try:
        role = iam.get_role(RoleName=ROLE_NAME)["Role"]
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return None, TrustPolicyDiff(available=False, reason="role_missing")
        return None, TrustPolicyDiff(available=False, reason=_client_error_reason(e, "GetRole"))
    return _statements_of(_decode_policy_document(role["AssumeRolePolicyDocument"])), None


def _diff_web_identity_trust(iam, infra) -> TrustPolicyDiff:
    from api.cloud_providers.aws import trust

    host = _launchpad_keyless_host()
    if host is None:
        return TrustPolicyDiff(available=False, reason="issuer_not_configured", trust_mode=trust.WEB_IDENTITY)
    statements, unavailable = _role_trust_statements(iam)
    if unavailable is not None:
        unavailable.trust_mode = trust.WEB_IDENTITY
        return unavailable
    subject = trust.web_identity_subject(infra)
    covering = [s for s in statements if _statement_covers_assume_role(s)]
    ours = [s for s in covering if _is_launchpad_keyless_statement(s, host)]
    primary = next((s for s in ours if subject in _as_list(s["Condition"]["StringEquals"].get(f"{host}:sub"))), None)
    siblings_by_external_id = [s for s in covering if s is not primary and _external_ids_from_statement(s)]
    extra = [_summarize_trust_statement(s) for s in covering
             if s is not primary and s not in ours and s not in siblings_by_external_id]
    problems = trust.web_identity_trust_problems({"Statement": covering}, infra, host)
    subjects = _as_list(primary["Condition"]["StringEquals"].get(f"{host}:sub")) if primary else []
    return TrustPolicyDiff(
        available=True,
        trust_mode=trust.WEB_IDENTITY,
        principal_matches=primary is not None,
        external_id_present=bool(subjects),
        external_id_matches=subject in subjects,
        extra_statements=extra,
        sibling_external_ids=len([x for x in subjects if x != subject]),
        problems=problems,
        identical=primary is not None and not problems and not extra,
    )


def _diff_trust_policy(iam, infra, platform_principal_arn: str) -> TrustPolicyDiff:
    try:
        role = iam.get_role(RoleName=ROLE_NAME)["Role"]
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return TrustPolicyDiff(available=False, reason="role_missing")
        return TrustPolicyDiff(available=False, reason=_client_error_reason(e, "GetRole"))

    trust_doc = _decode_policy_document(role["AssumeRolePolicyDocument"])
    statements = _statements_of(trust_doc)

    covering = [s for s in statements if _statement_covers_assume_role(s)]
    narrow = [s for s in covering if _is_narrow_assume_role_statement(s, platform_principal_arn)]

    primary = None
    if narrow:
        primary = next((s for s in narrow if str(infra.id) in _external_ids_from_statement(s)), narrow[0])

    keyless_host = _launchpad_keyless_host()
    extra_statements = [_summarize_trust_statement(s) for s in covering
                        if s is not primary and not _is_launchpad_keyless_statement(s, keyless_host)]

    sibling_external_ids = 0
    if primary is not None:
        principal_matches = True
        external_ids = _external_ids_from_statement(primary)
        external_id_present = bool(external_ids)
        external_id_matches = str(infra.id) in external_ids
        sibling_external_ids = len([e for e in external_ids if e != str(infra.id)])
    else:
        principal_matches = False
        external_id_present = False
        external_id_matches = False

    identical = (
        primary is not None
        and principal_matches
        and external_id_present
        and external_id_matches
        and not extra_statements
    )

    return TrustPolicyDiff(
        available=True,
        principal_matches=principal_matches,
        external_id_present=external_id_present,
        external_id_matches=external_id_matches,
        extra_statements=extra_statements,
        identical=identical,
        sibling_external_ids=sibling_external_ids,
    )


def _keyless(infra) -> bool:
    from api.cloud_providers.aws import trust

    return trust.trust_mode(infra) == trust.WEB_IDENTITY


def diff_live_policy(iam, infra, *, platform_principal_arn: str) -> LiveDriftReport:
    return LiveDriftReport(
        policy=_diff_managed_policy(iam, infra),
        trust_policy=_diff_web_identity_trust(iam, infra) if _keyless(infra)
        else _diff_trust_policy(iam, infra, platform_principal_arn),
    )
