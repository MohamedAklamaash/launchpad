import inspect
import json
import logging
import re
import uuid

import boto3
from api.cloud_providers.aws import iam_policy
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.cloud_providers.aws.iam_policy.live_diff import diff_live_policy
from api.repositories.infrastructure import InfrastructureRepository
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from api.services.terraform_worker import TF_MODULES_DIR, TerraformWorker
from botocore.config import Config
from django.conf import settings
from django.utils import timezone
from shared.enums.orchestrator import ComputeType

logger = logging.getLogger(__name__)


class EvidencePackNotFound(Exception):
    pass


class EvidencePackForbidden(Exception):
    pass


_MODULE_SOURCE_RE = re.compile(r'source\s*=\s*"\./modules/(\w+)"')

_MODULE_EXCLUSION_REASON = {
    "security": "CloudTrail + KMS logging",
    "secrets": "centralized secrets management",
    "cloud_optimizer": "cost-optimization advisories",
}

_IAM_STAR_LIMITATION_EKS = (
    "The EKS resource scoping above is defense in depth, not a containment boundary. "
    "The same policy grants `iam:*` on `*`, so the role can modify its own permissions "
    "and could reach a pre-existing cluster that way. The EKS scoping removes the "
    "one-API-call path to cluster-admin and makes any wider access require a deliberate, "
    "auditable IAM change; it does not make your existing clusters unreachable."
)

_IAM_STAR_LIMITATION_BASE = (
    "`iam:*` is granted on `*`. This grant is account-wide: the launchpad-* role naming "
    "this policy uses is a convention, not an enforced boundary, and the role can grant "
    "itself broader access than what is documented in this pack."
)

_CE_LIMITATION = (
    "This policy grants a `ce:` (Cost Explorer) action. Cost Explorer has no per-resource "
    "scoping to grant against, so this gives Launchpad visibility into the account's "
    "entire billing history, not just this infrastructure's."
)


def _modules_in(fn) -> set[str]:
    return set(_MODULE_SOURCE_RE.findall(inspect.getsource(fn)))


def _layout_modules(layout, compute_type: str) -> set[str]:
    return {*layout.roles.values(), layout.compute[compute_type], *layout.databases.values()}


def _compute_type_modules(compute_type: str) -> set[str]:
    from api.cloud_providers.registry import adapter_for

    layout = adapter_for("aws").layout_for(compute_type)
    if layout is not None:
        return _layout_modules(layout, compute_type)
    generator = {
        ComputeType.EKS: TerraformWorker._generate_config_eks,
        ComputeType.EC2: TerraformWorker._generate_config_ec2,
    }.get(compute_type, TerraformWorker._generate_config_ecs)
    return _modules_in(generator) | _modules_in(TerraformWorker._build_module_block)


def _managed_database_modules() -> set[str]:
    return _modules_in(TerraformWorker._db_module_blocks)


def instantiated_terraform_modules() -> set[str]:
    from api.cloud_providers.registry import adapter_for

    layout = adapter_for("aws").terraform_layout
    layout_modules = set().union(*(_layout_modules(layout, c) for c in layout.compute)) if layout else set()
    return (
        _compute_type_modules(ComputeType.ECS_FARGATE) | _compute_type_modules(ComputeType.EKS)
        | _compute_type_modules(ComputeType.EC2)
        | _managed_database_modules() | layout_modules
    )


def all_terraform_modules() -> set[str]:
    modules_dir = TF_MODULES_DIR / "modules"
    return {path.name for path in modules_dir.iterdir() if path.is_dir()}


def _has_ce_action(document: dict) -> bool:
    for statement in document.get("Statement", []):
        action = statement.get("Action") or statement.get("NotAction")
        actions = [action] if isinstance(action, str) else (action or [])
        if any(a.lower().startswith("ce:") for a in actions):
            return True
    return False


def _account_wide_actions(document: dict) -> list[str]:
    actions: list[str] = []
    for statement in document.get("Statement", []):
        if statement.get("Effect") != "Allow":
            continue
        if "NotAction" in statement or "NotResource" in statement:
            continue
        resource = statement.get("Resource")
        resources = [resource] if isinstance(resource, str) else (resource or [])
        if "*" not in resources:
            continue
        action = statement.get("Action")
        actions.extend([action] if isinstance(action, str) else (action or []))

    seen: set[str] = set()
    ordered: list[str] = []
    for action in actions:
        if action not in seen:
            seen.add(action)
            ordered.append(action)
    return ordered


def _capability_narrative_lines() -> list[str]:
    return [note if note.startswith("  ") else f"- {note}" for note in iam_policy.notes()]


def _keyless(infra) -> bool:
    from api.cloud_providers.aws import trust

    return trust.trust_mode(infra) == trust.WEB_IDENTITY


def _expected_keyless_trust_policy_document(infra) -> dict:
    from api.cloud_providers.aws import trust
    from api.services import oidc_issuer

    try:
        host = oidc_issuer.issuer_host()
    except oidc_issuer.OidcIssuerError:
        host = "<launchpad issuer host>"
    return {
        "Version": iam_policy.IAM_POLICY_LANGUAGE_VERSION,
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Federated": f"arn:aws:iam::{infra.code}:oidc-provider/{host}"},
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {"StringEquals": {
                    f"{host}:aud": trust.WEB_IDENTITY_AUDIENCE,
                    f"{host}:sub": [trust.web_identity_subject(infra)],
                }},
            }
        ],
    }


def _expected_trust_policy_document(infra) -> dict:
    if _keyless(infra):
        return _expected_keyless_trust_policy_document(infra)
    return {
        "Version": iam_policy.IAM_POLICY_LANGUAGE_VERSION,
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"AWS": settings.LAUNCHPAD_PLATFORM_PRINCIPAL_ARN},
                "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"sts:ExternalId": str(infra.id)}},
            }
        ],
    }


def _iam_client_for(infra):
    credentials = authenticate_infrastructure(infra)
    return boto3.client(
        "iam",
        aws_access_key_id=credentials["aws_access_key_id"],
        aws_secret_access_key=credentials["aws_secret_access_key"],
        aws_session_token=credentials.get("aws_session_token"),
        config=Config(connect_timeout=5, read_timeout=8, retries={"max_attempts": 2}),
    )


def _unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason}


def _live_drift(infra) -> dict:
    if infra.is_mock:
        return {
            "note": "mock infrastructure — live diff unavailable",
            "policy": _unavailable("mock_infrastructure"),
            "trust_policy": _unavailable("mock_infrastructure"),
        }
    try:
        iam = _iam_client_for(infra)
        report = diff_live_policy(iam, infra, platform_principal_arn=settings.LAUNCHPAD_PLATFORM_PRINCIPAL_ARN)
    except Exception:
        logger.exception("Evidence pack live-diff failed for infra %s", infra.id)
        return {
            "note": "Could not assume this infrastructure's role in AWS to check live drift.",
            "policy": _unavailable("assume_role_failed"),
            "trust_policy": _unavailable("assume_role_failed"),
        }
    return {"note": None, **report.to_dict()}


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _other_policies_line(other: dict) -> str:
    attached = other.get("attached", [])
    inline = other.get("inline", [])
    return (
        f"  **This role also has {_plural(len(attached), 'other attached policy', 'other attached policies')} "
        f"and {_plural(len(inline), 'inline policy', 'inline policies')}** that this pack does not read the "
        "contents of — see `drift.json` for their names/ARNs. Any of them can independently widen this role's "
        "access."
    )


def _drift_summary_markdown(drift: dict, compute_type: str) -> str:
    if drift.get("note"):
        return drift["note"]

    lines = []
    policy = drift.get("policy", {})
    expected_types = policy.get("expected_compute_types") or []
    if set(expected_types) - {compute_type}:
        siblings = ", ".join(f"`{t}`" for t in sorted(set(expected_types) - {compute_type}))
        lines.append(
            f"- **This role is shared with a sibling infrastructure that needs {siblings}.** "
            f"The live drift below is compared against the union of every compute_type this "
            f"role serves, so grants beyond a standalone `{compute_type}` infrastructure are "
            f"expected here, not drift. `policy.expected.json` in this pack still reflects only "
            f"this infrastructure's own `{compute_type}` document — it is not that union."
        )
    if not policy.get("available"):
        lines.append(f"- Managed policy: unavailable ({policy.get('reason')}).")
    elif policy.get("identical"):
        lines.append("- Managed policy: identical to the expected document.")
    else:
        missing_allows = policy.get("missing_allows", [])
        missing_denies = policy.get("missing_denies", [])
        extra_allows = policy.get("extra_allows", [])
        extra_denies = policy.get("extra_denies", [])
        lines.append(
            f"- Managed policy: {_plural(len(missing_allows), 'missing allow', 'missing allows')}, "
            f"{_plural(len(extra_allows), 'extra allow', 'extra allows')}, "
            f"{_plural(len(missing_denies), 'missing deny', 'missing denies')}, "
            f"{_plural(len(extra_denies), 'extra deny', 'extra denies')} — see `drift.json`."
        )
        if missing_denies or extra_allows:
            lines.append(
                "  **A missing Deny or an extra Allow both mean this account grants wider "
                "access than Launchpad's policy intends.** An extra Allow grants something "
                "beyond what was expected; a missing Deny removes a backstop (for example "
                "the EKS access-entry restriction) that was supposed to still apply."
            )

    if policy.get("other_policies"):
        lines.append(_other_policies_line(policy["other_policies"]))

    trust = drift.get("trust_policy", {})
    if not trust.get("available"):
        lines.append(f"- Trust policy: unavailable ({trust.get('reason')}).")
    elif trust.get("identical"):
        if trust.get("trust_mode") == "web_identity":
            lines.append("- Trust policy: matches the expected keyless shape (Launchpad's OIDC issuer, "
                         "aud and this infrastructure's subject pinned with StringEquals).")
        else:
            lines.append("- Trust policy: matches the expected shape (correct ExternalId and principal).")
    else:
        lines.append("- Trust policy: does not match the expected shape — see `drift.json`.")
        for problem in trust.get("problems") or []:
            lines.append(f"  - {problem}")
        if trust.get("extra_statements"):
            lines.append(
                f"  **{_plural(len(trust['extra_statements']), 'additional statement', 'additional statements')} "
                "on this role also grant (or could grant) role assumption** — this can let a "
                "principal other than Launchpad assume the role, or widen who Launchpad's own "
                "statement trusts."
            )
    if trust.get("sibling_external_ids") and trust.get("trust_mode") == "web_identity":
        lines.append(
            f"  This role's keyless statement also lists "
            f"{_plural(trust['sibling_external_ids'], 'other infrastructure subject', 'other infrastructure subjects')} — "
            "expected when this AWS account hosts more than one Launchpad infrastructure "
            "and not counted as drift."
        )
    elif trust.get("sibling_external_ids"):
        lines.append(
            f"  This role's trust statement also lists "
            f"{_plural(trust['sibling_external_ids'], 'other ExternalId', 'other ExternalIds')} — "
            "expected when this AWS account hosts more than one Launchpad infrastructure "
            "and not counted as drift."
        )
    return "\n".join(lines)


def _excluded_modules_line(excluded: list[str]) -> str:
    labeled = ", ".join(
        f"`{m}` ({_MODULE_EXCLUSION_REASON.get(m, 'purpose not documented in this pack')})" for m in excluded
    )
    line = (
        "Terraform modules " + labeled + " exist in this codebase under "
        "`infra/aws/modules/` but no generator path ever instantiates them for any "
        "infrastructure."
    )
    logging_modules = sorted({"security", "secrets"} & set(excluded))
    if logging_modules:
        names = " and ".join(f"`{m}`" for m in logging_modules)
        verb = "are" if len(logging_modules) > 1 else "is"
        line += (
            f" In particular, {names} {verb} not applied, so this pack makes no "
            "CloudTrail, audit-logging, or centralized-secrets-management claim about "
            "your account."
        )
    return line


def _limitations_lines(
    compute_type: str, compute_type_modules: set[str], db_modules: set[str], excluded: list[str], policy_doc: dict
) -> list[str]:
    lines = ["## Honest limitations", ""]
    lines.append(f"- {_IAM_STAR_LIMITATION_EKS}" if compute_type == ComputeType.EKS else f"- {_IAM_STAR_LIMITATION_BASE}")
    account_wide = _account_wide_actions(policy_doc)
    if account_wide:
        lines.append(
            "- These actions are granted account-wide (`Resource: \"*\"`), not scoped to "
            "resources this infrastructure created: " + ", ".join(f"`{a}`" for a in account_wide) + "."
        )
    if excluded:
        lines.append(f"- {_excluded_modules_line(excluded)}")
    lines.append(
        "- The modules listed as applied for this compute_type ("
        + ", ".join(f"`{m}`" for m in sorted(compute_type_modules))
        + ") are what every infrastructure of this compute_type gets, regardless of "
        "whether it has ever deployed anything. Managed-database modules ("
        + ", ".join(f"`{m}`" for m in sorted(db_modules))
        + ") are different: they are only present in this infrastructure's actual "
        "Terraform config while it has a live managed database, and disappear again once "
        "one is deleted — this pack does not check whether one currently exists."
    )
    if _has_ce_action(policy_doc):
        lines.append(f"- {_CE_LIMITATION}")
    return lines


def _render_evidence_markdown(infra, manifest: dict, drift: dict, limitations: list[str]) -> str:
    policy_version = manifest["policy_version"]
    applied = policy_version["applied"]
    lines = [
        f"# Compliance evidence pack — infrastructure {infra.id}",
        "",
        (
            f"Generated {manifest['generated_at']}. Every section below is rendered from "
            "Launchpad's IAM policy source of truth and this infrastructure's own record, "
            "not hand-authored — see `manifest.json` for the raw values."
        ),
        "",
        "## Policy version",
        "",
        f"- Current published version: v{policy_version['current']}",
        f"- Version required for compute_type `{infra.compute_type}`: v{policy_version['required_for_compute_type']}",
        f"- Version this infrastructure last reported applying: {'v' + str(applied) if applied is not None else 'never recorded'}",
        f"- Refresh required: {policy_version['refresh_required']}",
        "",
        "## What Launchpad can do in your account",
        "",
        *_capability_narrative_lines(),
        "",
        "## Trust policy",
        "",
        (
            f"Launchpad assumes `LaunchpadDeploymentRole` with `sts:AssumeRoleWithWebIdentity`, using a "
            f"5-minute token signed by its own OIDC issuer whose subject is `infra:{infra.id}`; it holds no "
            "AWS keys for this account. See `trust-policy.expected.json` for the exact expected shape."
            if _keyless(infra) else
            f"Launchpad assumes `LaunchpadDeploymentRole` with `ExternalId` set to this "
            f"infrastructure's id (`{infra.id}`). See `trust-policy.expected.json` for the "
            "exact expected shape."
        ),
        "",
        "## Live drift",
        "",
        _drift_summary_markdown(drift, infra.compute_type),
        "",
        *limitations,
        "",
        "## Terraform modules applied",
        "",
        (
            "The lists below are what the *current* provisioning worker emits; an "
            "infrastructure provisioned by an older version of the generator may differ "
            "from this."
        ),
        "",
        "- Applied for compute_type `" + infra.compute_type + "`: "
        + ", ".join(f"`{m}`" for m in manifest["terraform_modules"]["applied_for_compute_type"]),
        "- Applied only while a managed database exists on this infrastructure: "
        + ", ".join(f"`{m}`" for m in manifest["terraform_modules"]["applied_per_managed_database"]),
        "- Never instantiated by any generator path: "
        + ", ".join(f"`{m}`" for m in manifest["terraform_modules"]["never_instantiated"]),
        "",
    ]
    return "\n".join(lines)


def aws_evidence_files(infra) -> dict:
    compute_type = infra.compute_type
    policy_doc = iam_policy.document(compute_type)
    trust_doc = _expected_trust_policy_document(infra)
    drift = _live_drift(infra)
    compute_type_modules = _compute_type_modules(compute_type)
    db_modules = _managed_database_modules()
    excluded = sorted(all_terraform_modules() - instantiated_terraform_modules())

    manifest = {
        "infrastructure_id": str(infra.id),
        "compute_type": compute_type,
        "is_mock": infra.is_mock,
        "generated_at": timezone.now().isoformat(),
        "policy_version": {
            "current": iam_policy.version(),
            "applied": infra.policy_version,
            "required_for_compute_type": iam_policy.required_version_for(compute_type),
            "refresh_required": infra.policy_refresh_required(),
        },
        "terraform_modules": {
            "applied_for_compute_type": sorted(compute_type_modules),
            "applied_per_managed_database": sorted(db_modules),
            "never_instantiated": excluded,
        },
    }
    limitations = _limitations_lines(compute_type, compute_type_modules, db_modules, excluded, policy_doc)
    evidence_md = _render_evidence_markdown(infra, manifest, drift, limitations)

    return {
        "EVIDENCE.md": evidence_md,
        "manifest.json": json.dumps(manifest, indent=2),
        "policy.expected.json": iam_policy.document_json(compute_type),
        "trust-policy.expected.json": json.dumps(trust_doc, indent=2),
        "drift.json": json.dumps(drift, indent=2),
    }


def build_evidence_pack(infra) -> bytes:
    from api.cloud_providers.registry import adapter_for
    from api.services.exit_export import zip_files

    return zip_files(adapter_for(infra.cloud_provider).evidence_pack_files(infra))


class EvidencePackService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()

    def get_pack(self, user_id, infra_id, actor=None) -> tuple[bytes, "object"]:
        infra = self._get_owned_infra(user_id, infra_id, actor)
        return build_evidence_pack(infra), infra

    def _get_owned_infra(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            try:
                return get_infra_with_capability(actor, infra_id, Capability.MANAGE_INFRASTRUCTURE)
            except LookupError:
                raise EvidencePackNotFound("Infrastructure not found") from None
            except PermissionError:
                raise EvidencePackForbidden("Only the infrastructure owner can download the evidence pack") from None
        try:
            uuid.UUID(str(infra_id))
        except ValueError:
            raise EvidencePackNotFound("Infrastructure not found")
        infra = self.infra_repo.get_by_id(user_id, infra_id)
        if not infra:
            raise EvidencePackNotFound("Infrastructure not found")
        if str(infra.user_id) != str(user_id):
            raise EvidencePackForbidden("Only the infrastructure owner can download the evidence pack")
        return infra
