"""How Launchpad gets temporary credentials for a customer's LaunchpadDeploymentRole.

Two trust modes coexist, stored per infrastructure in `provider_identity.trust_mode`:

external_id   the platform IAM user calls sts:AssumeRole with ExternalId = infrastructure id.
              Needs Launchpad AWS keys. Every infrastructure connected before keyless trust.
web_identity  infrastructure-service signs a 5-minute token (sub = infra:<id>, aud = sts.amazonaws.com)
              and calls sts:AssumeRoleWithWebIdentity, an unsigned call: no Launchpad AWS keys.

New infrastructures get `default_trust_mode()`: web_identity once Launchpad's OIDC issuer is
configured, unless AWS_DEFAULT_TRUST_MODE=external_id (rollback). An infrastructure only moves to
web_identity after Launchpad has assumed its role that way (onboarding or the refresh callback).
"""
import logging
import re
import time

import boto3
from api.cloud_providers.aws.iam_policy import web_identity_trust
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

EXTERNAL_ID = "external_id"
WEB_IDENTITY = "web_identity"
TRUST_MODES = (EXTERNAL_ID, WEB_IDENTITY)
ROLE_NAME = "LaunchpadDeploymentRole"
# The binding lives in policy.json (web_identity_trust) so these tokens and the script's trust
# conditions cannot drift apart.
WEB_IDENTITY_AUDIENCE = web_identity_trust()["audience"]
SUBJECT_PREFIX = web_identity_trust()["subject_prefix"]
_IDP_RETRIES = 2
_STS_CONFIG = {"connect_timeout": 5, "read_timeout": 10, "retries": {"max_attempts": 2}}


class TrustUnavailable(Exception):
    """This deployment cannot use the infrastructure's trust mode (keys or issuer not configured)."""


class TrustTooBroad(ValueError):
    """The role trusts Launchpad's issuer without pinning aud and sub exactly, so a token minted for
    another Launchpad infrastructure could assume it. Launchpad refuses to use such a role."""


_WILDCARDS = ("*", "?", "$")
_WEB_IDENTITY_ACTION = "sts:AssumeRoleWithWebIdentity"


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _iam_pattern_matches(pattern, action) -> bool:
    """IAM action matching: case-insensitive, `*` and `?` wildcards, nothing else special."""
    regex = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in str(pattern))
    return re.fullmatch(regex, action, flags=re.IGNORECASE | re.DOTALL) is not None


def _allows_web_identity(statement) -> bool:
    """Whether the statement can grant sts:AssumeRoleWithWebIdentity, the way IAM evaluates it:
    `sts:AssumeRole*`, `STS:assumerolewithwebidentity` and an Allow with NotAction all can."""
    if statement.get("Effect") != "Allow":
        return False
    if "NotAction" in statement:
        return not any(_iam_pattern_matches(a, _WEB_IDENTITY_ACTION) for a in _as_list(statement["NotAction"]))
    return any(_iam_pattern_matches(a, _WEB_IDENTITY_ACTION) for a in _as_list(statement.get("Action")))


def _could_admit_our_tokens(statement, provider_suffix) -> bool:
    """Whether the statement's principal can be Launchpad's OIDC provider: the provider itself, or
    any wildcard principal ("*", {"AWS": "*"}, {"Federated": "*"}, NotPrincipal)."""
    if "NotPrincipal" in statement:
        return True
    principal = statement.get("Principal")
    if principal == "*":
        return True
    if not isinstance(principal, dict):
        return False
    if "*" in _as_list(principal.get("AWS")):
        return True
    return any(str(p) == "*" or str(p).endswith(provider_suffix) for p in _as_list(principal.get("Federated")))


def web_identity_trust_problems(trust_document, infra, issuer_host) -> list:
    """Why this role's trust policy does not bind Launchpad's tokens to exact subjects, or []."""
    provider_suffix = f":oidc-provider/{issuer_host}"
    statements = [s for s in _as_list((trust_document or {}).get("Statement")) if isinstance(s, dict)]
    ours = [s for s in statements if _allows_web_identity(s) and _could_admit_our_tokens(s, provider_suffix)]
    if not ours:
        return ["no statement trusts Launchpad's OIDC provider"]
    problems = []
    for statement in ours:
        condition = statement.get("Condition") or {}
        if set(condition) != {"StringEquals"}:
            problems.append("conditions other than StringEquals (StringLike, ForAnyValue, ...) are not accepted")
            continue
        equals = condition["StringEquals"]
        audiences = _as_list(equals.get(f"{issuer_host}:aud"))
        subjects = _as_list(equals.get(f"{issuer_host}:sub"))
        if audiences != [WEB_IDENTITY_AUDIENCE]:
            problems.append(f"{issuer_host}:aud must equal exactly {WEB_IDENTITY_AUDIENCE}")
        if not subjects:
            problems.append(f"{issuer_host}:sub is missing")
        # The role may not be the caller's (any tenant can name any account id), so its values are
        # never echoed back: the caller learns which rule failed, not what the role contains.
        if any(not str(s).startswith(SUBJECT_PREFIX) or any(c in str(s) for c in _WILDCARDS) for s in subjects):
            problems.append(f"{issuer_host}:sub lists a value that is not an exact infra:<id>")
        if subjects and web_identity_subject(infra) not in subjects:
            problems.append(f"{issuer_host}:sub does not list {web_identity_subject(infra)}")
    return problems


def verify_web_identity_trust(infra, credentials) -> None:
    """Reads the role's trust policy with the session just obtained and refuses a role whose trust
    lets other Launchpad subjects in. STS alone would accept an aud-only trust policy for anyone."""
    from api.services import oidc_issuer

    iam = boto3.client(
        "iam", aws_access_key_id=credentials["AccessKeyId"], aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"], config=Config(**_STS_CONFIG),
    )
    document = iam.get_role(RoleName=ROLE_NAME)["Role"]["AssumeRolePolicyDocument"]
    if isinstance(document, str):
        import json
        from urllib.parse import unquote

        document = json.loads(unquote(document))
    problems = web_identity_trust_problems(document, infra, oidc_issuer.issuer_host())
    if problems:
        raise TrustTooBroad(
            f"{ROLE_NAME}'s trust policy must pin Launchpad's tokens to this infrastructure: "
            + "; ".join(problems) + ". Re-run the setup command from the dashboard.")


def role_arn(infra) -> str:
    return f"arn:aws:iam::{infra.code}:role/{ROLE_NAME}"


def web_identity_subject(infra) -> str:
    return f"{SUBJECT_PREFIX}{infra.id}"


def trust_mode(infra) -> str:
    identity = getattr(infra, "provider_identity", None)
    identity = identity if isinstance(identity, dict) else {}
    mode = identity.get("trust_mode")
    return mode if mode in TRUST_MODES else EXTERNAL_ID


def issuer_configured() -> bool:
    from api.services import oidc_issuer

    return oidc_issuer.configured()


def default_trust_mode() -> str:
    from api.common.envs.application import keyless_trust_default

    return WEB_IDENTITY if keyless_trust_default() and issuer_configured() else EXTERNAL_ID


def available(mode) -> bool:
    if mode == WEB_IDENTITY:
        return issuer_configured()
    from api.common.envs.application import PLATFORM_AWS_ENV_VARS
    from shared.mode import platform_aws_configured

    return platform_aws_configured(PLATFORM_AWS_ENV_VARS)


def with_trust_mode(identity, mode) -> dict:
    return {**(identity if isinstance(identity, dict) else {}), "trust_mode": mode}


def _external_id(infra, duration, session_name, policy):
    from api.common.envs.application import app_config, require_platform_aws_configured

    require_platform_aws_configured()
    sts = boto3.client(
        "sts", aws_access_key_id=app_config.aws_access_key_id,
        aws_secret_access_key=app_config.aws_secret_access_key, config=Config(**_STS_CONFIG),
    )
    kwargs = {"RoleArn": role_arn(infra), "RoleSessionName": session_name, "ExternalId": str(infra.id),
                  "DurationSeconds": duration}
    if policy:
        kwargs["Policy"] = policy
    return sts.assume_role(**kwargs)


def _assume_with_token(sts, infra, duration, session_name, policy):
    from api.services import oidc_issuer

    for attempt in range(_IDP_RETRIES + 1):
        token = oidc_issuer.mint(web_identity_subject(infra), WEB_IDENTITY_AUDIENCE)
        kwargs = {"RoleArn": role_arn(infra), "RoleSessionName": session_name, "WebIdentityToken": token.token,
                  "DurationSeconds": duration}
        if policy:
            kwargs["Policy"] = policy
        try:
            return sts.assume_role_with_web_identity(**kwargs)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "IDPCommunicationError" or attempt == _IDP_RETRIES:
                raise
            logger.warning("STS could not reach Launchpad's issuer for infra %s; retrying", infra.id)
            time.sleep(1 + attempt)
    raise AssertionError("unreachable")


def _web_identity(infra, duration, session_name, policy):
    from api.services import oidc_issuer

    if not oidc_issuer.configured():
        raise TrustUnavailable("Launchpad's OIDC issuer is not configured on this deployment")
    # Unsigned: AssumeRoleWithWebIdentity takes no AWS credentials, and resolving a credential
    # chain here would only find none (or IMDS timeouts) in a keyless container.
    sts = boto3.client("sts", region_name="us-east-1", config=Config(signature_version=UNSIGNED, **_STS_CONFIG))
    # Every use first proves the role pins aud and sub; a session narrowed by a session policy
    # cannot read the role, so it is checked with a short unnarrowed session first.
    response = _assume_with_token(sts, infra, duration if not policy else 900, session_name, None)
    verify_web_identity_trust(infra, response["Credentials"])
    if not policy:
        return response
    return _assume_with_token(sts, infra, duration, session_name, policy)


_ASSUMERS = {EXTERNAL_ID: _external_id, WEB_IDENTITY: _web_identity}


def assume(infra, duration_seconds, *, mode=None, session_name=None, policy=None) -> dict:
    """Raw STS response for the infrastructure's role in `mode` (default: its stored trust mode)."""
    mode = mode or trust_mode(infra)
    return _ASSUMERS[mode](infra, duration_seconds, session_name or f"launchpad-{infra.id}", policy)
