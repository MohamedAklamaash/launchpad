#!/bin/bash
set -e

########################################
# USAGE
########################################

if [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
  cat <<USAGE
Usage: $0

Idempotent setup for the LaunchpadDeploymentRole in YOUR AWS account so the
Launchpad platform can deploy on your behalf via cross-account assume-role.

Safe to run repeatedly. On every run it ensures the role, the deployment
policy (latest permissions), and the trust policy are up to date:
  - first run  -> creates the role + policy, then posts the onboarding callback
  - later runs -> refreshes the policy version + trust policy in place; posts the
                  policy-refresh callback when a script API key is provided

Which callback fires is decided by the credentials present:
  - LAUNCHPAD_ONBOARDING_TOKEN set -> onboarding callback (first-time bootstrap)
  - LAUNCHPAD_API_KEY set          -> policy-refresh callback (attributed refresh)

Environment variables (all optional unless noted):
  LAUNCHPAD_TRUST_MODE             How Launchpad reaches your account: "web_identity" (keyless: your
                                   account trusts Launchpad's OIDC issuer; no Launchpad AWS keys) or
                                   "external_id" (default: a Launchpad IAM user with ExternalId).
                                   The dashboard's generated command sets this for you.
  LAUNCHPAD_OIDC_ISSUER            Launchpad's OIDC issuer (https origin). Required for web_identity;
                                   when set, an existing keyless trust on the role is always kept.
  LAUNCHPAD_PLATFORM_ACCOUNT_ID    Launchpad platform AWS account ID the trust policy must name as
                                   principal. Required for external_id unless LAUNCHPAD_MOCK=1. The
                                   dashboard's generated command sets this for you.
  LAUNCHPAD_PLATFORM_USER          Launchpad platform IAM user name. Required for external_id unless
                                   LAUNCHPAD_MOCK=1. The dashboard's generated command sets this for you.
  LAUNCHPAD_EXTERNAL_ID            Per-customer ExternalId binding the trust policy (defaults to LAUNCHPAD_INFRA_ID)
  LAUNCHPAD_REGION                 AWS region for deployment (default: us-east-1)
  LAUNCHPAD_COMPUTE_TYPE           Infra compute target: "ecs_fargate" (default), "eks" or "ec2".
  LAUNCHPAD_INFRA_ID               Infra UUID; required for either callback
  LAUNCHPAD_CALLBACK_URL           Launchpad callback URL; required for either callback
  LAUNCHPAD_ONBOARDING_TOKEN       Single-use onboarding token (first-time bootstrap)
  LAUNCHPAD_API_KEY                Per-user script API key (attributed policy refresh)
  LAUNCHPAD_MOCK                   Set to "1" for dev/mock mode: skips every AWS call and just
                                   posts the callback (zero-cost demo / e2e). Requires
                                   LAUNCHPAD_ACCOUNT_ID.
  LAUNCHPAD_ACCOUNT_ID             AWS Account ID to report in mock mode (must match infra.code).
  LAUNCHPAD_EXPECTED_ACCOUNT_ID    AWS account this infrastructure was created for. When set, the
                                   script aborts before changing anything if you are signed in to a
                                   different account. The dashboard's generated command sets it.
  LAUNCHPAD_ALLOW_NO_EXTERNAL_ID   Escape hatch: set to literally "1" (NOT "true"/"yes") to skip
                                   the ExternalId requirement. Advanced/manual setups only —
                                   weakens cross-account assume-role protection. NOT RECOMMENDED.
USAGE
  exit 0
fi

# The whole script lives in main, called on the last line. A download cut off mid-stream
# (`curl | bash`) then fails to parse and executes nothing. The body is deliberately not
# re-indented so the generated policy region below stays byte-identical.
main() {

REQUIRED_PERMISSIONS="sts:GetCallerIdentity
iam:GetRole iam:CreateRole iam:UpdateAssumeRolePolicy iam:UpdateRole iam:TagRole
iam:GetPolicy iam:GetPolicyVersion iam:ListPolicyVersions
iam:CreatePolicy iam:CreatePolicyVersion iam:DeletePolicyVersion iam:AttachRolePolicy"
# Keyless trust (LAUNCHPAD_TRUST_MODE=web_identity) also manages the IAM OIDC identity provider.
OIDC_REQUIRED_PERMISSIONS="iam:GetOpenIDConnectProvider iam:CreateOpenIDConnectProvider
iam:AddClientIDToOpenIDConnectProvider iam:TagOpenIDConnectProvider"

_print_required_permissions() {
  echo "IAM permissions your AWS identity needs for this script (an administrator has them all):"
  printf '  %s\n' $REQUIRED_PERMISSIONS
  [ "${TRUST_MODE:-}" = web_identity ] && printf '  %s\n' $OIDC_REQUIRED_PERMISSIONS
  return 0
}

# An organization SCP, a permissions boundary, or an MFA-required session can each
# deny these calls even when the identity's own policy allows them.
_abort_aws() {
  echo "" >&2
  echo "ERROR: AWS rejected the step '$1':" >&2
  printf '%s\n' "$2" | sed 's/^/  /' >&2
  case "$2" in
    *AccessDenied*|*UnauthorizedOperation*|*"not authorized"*|*"explicit deny"*)
      echo "" >&2
      echo "Your AWS identity is missing a permission for this step, or an organization SCP," >&2
      echo "a permissions boundary, or a session that requires MFA is blocking it." >&2
      _print_required_permissions >&2
      ;;
  esac
  exit 1
}

# 0 = exists, 1 = NoSuchEntity. Any other failure (AccessDenied, throttling, expired
# credentials) aborts: reading it as "does not exist" would make the script create or
# overwrite things on false information.
_iam_exists() {
  local what="$1" out
  shift
  if out=$("$@" 2>&1); then
    return 0
  fi
  case "$out" in
    *NoSuchEntity*) return 1 ;;
  esac
  _abort_aws "$what" "$out"
}

_on_exit() {
  local rc=$?
  if [ -n "${WORK_DIR:-}" ]; then
    rm -rf "$WORK_DIR"
  fi
  if [ "$rc" -ne 0 ]; then
    echo "" >&2
    echo "Launchpad setup did not finish. See the message above for what to do next." >&2
  fi
}

ROLE_NAME="LaunchpadDeploymentRole"
POLICY_NAME="LaunchpadDeploymentPolicy"

MOCK_MODE="${LAUNCHPAD_MOCK:-0}"
# Reported on both callbacks so a production Launchpad can refuse a mock run outright.
if [ "$MOCK_MODE" = "1" ]; then MOCK_JSON=true; else MOCK_JSON=false; fi

# No hardcoded default: a stale platform account/user here builds a trust policy naming
# the wrong AWS principal, which IAM rejects at role-creation time with
# "MalformedPolicyDocument: Invalid principal". A hardcoded value here has gone stale
# before. The dashboard's generated command always sets both from the server's own
# LAUNCHPAD_PLATFORM_PRINCIPAL_ARN, so it never has to guess. Mock mode still needs a
# value to render a trust policy with (nothing real is ever created), so it falls back
# to the same placeholder core/settings.py uses for LAUNCHPAD_PLATFORM_PRINCIPAL_ARN in
# MODE=dev.
TRUST_MODE="${LAUNCHPAD_TRUST_MODE:-external_id}"
case "$TRUST_MODE" in
  external_id|web_identity) ;;
  *)
    echo "ERROR: LAUNCHPAD_TRUST_MODE must be \"web_identity\" or \"external_id\" (got \"${TRUST_MODE}\")." >&2
    exit 1
    ;;
esac
# Launchpad's OIDC issuer: the IAM OIDC provider is named after its host, and so are the trust
# policy's condition keys (<host>:aud, <host>:sub). Validated strictly because it is written into
# the trust policy document.
OIDC_ISSUER="${LAUNCHPAD_OIDC_ISSUER:-}"
OIDC_HOST=""
if [ -n "$OIDC_ISSUER" ]; then
  OIDC_HOST="${OIDC_ISSUER#https://}"
  if [ "$MOCK_MODE" = "1" ] && [ "$OIDC_HOST" = "$OIDC_ISSUER" ]; then
    OIDC_HOST="${OIDC_ISSUER#http://}"
  fi
  case "$OIDC_HOST" in
    ""|*[!a-z0-9.:-]*|"$OIDC_ISSUER")
      echo "ERROR: LAUNCHPAD_OIDC_ISSUER must be an https:// origin with no path (got \"${OIDC_ISSUER}\")." >&2
      echo "       Copy the command again from the Launchpad dashboard." >&2
      exit 1
      ;;
  esac
fi
if [ "$TRUST_MODE" = "web_identity" ]; then
  if [ -z "$OIDC_ISSUER" ]; then
    echo "ERROR: LAUNCHPAD_TRUST_MODE=web_identity needs LAUNCHPAD_OIDC_ISSUER (Launchpad's issuer URL)." >&2
    echo "       Copy the command again from the Launchpad dashboard." >&2
    exit 1
  fi
  case "${LAUNCHPAD_INFRA_ID:-}" in
    ""|*[!A-Za-z0-9-]*)
      echo "ERROR: LAUNCHPAD_TRUST_MODE=web_identity needs LAUNCHPAD_INFRA_ID (your infrastructure id)." >&2
      exit 1
      ;;
  esac
fi

if [ "$MOCK_MODE" = "1" ]; then
  TRUSTED_ACCOUNT_ID="${LAUNCHPAD_PLATFORM_ACCOUNT_ID:-000000000000}"
  PLATFORM_USER="${LAUNCHPAD_PLATFORM_USER:-dev-placeholder}"
elif [ "$TRUST_MODE" = "web_identity" ]; then
  # Keyless: no Launchpad IAM user. Only an existing ExternalId statement for other
  # infrastructures on this role is kept, with the principal it already names.
  TRUSTED_ACCOUNT_ID="${LAUNCHPAD_PLATFORM_ACCOUNT_ID:-}"
  PLATFORM_USER="${LAUNCHPAD_PLATFORM_USER:-}"
else
  if [ -z "${LAUNCHPAD_PLATFORM_ACCOUNT_ID:-}" ]; then
    echo "ERROR: LAUNCHPAD_PLATFORM_ACCOUNT_ID is required (the Launchpad platform AWS" >&2
    echo "       account id your trust policy must name as principal). The dashboard's" >&2
    echo "       generated command sets this for you; set LAUNCHPAD_MOCK=1 for local" >&2
    echo "       dev/mock runs instead." >&2
    exit 1
  fi
  if [ -z "${LAUNCHPAD_PLATFORM_USER:-}" ]; then
    echo "ERROR: LAUNCHPAD_PLATFORM_USER is required (the Launchpad platform IAM user" >&2
    echo "       your trust policy must name as principal). The dashboard's generated" >&2
    echo "       command sets this for you; set LAUNCHPAD_MOCK=1 for local dev/mock runs" >&2
    echo "       instead." >&2
    exit 1
  fi
  TRUSTED_ACCOUNT_ID="$LAUNCHPAD_PLATFORM_ACCOUNT_ID"
  PLATFORM_USER="$LAUNCHPAD_PLATFORM_USER"
fi

# Default ExternalId to the infra UUID — backend uses infra.id as ExternalId on AssumeRole, so binding
# the trust policy to it by default removes a manual setup step for customers using the dashboard flow.
ASSUME_EXTERNAL_ID="${LAUNCHPAD_EXTERNAL_ID:-${LAUNCHPAD_INFRA_ID:-}}"

# Selects which IAM statements the generated policy region below applies. Keep the
# default in sync with policy_data.DEFAULT_COMPUTE_TYPE.
COMPUTE_TYPE="${LAUNCHPAD_COMPUTE_TYPE:-ecs_fargate}"
REQUESTED_COMPUTE_TYPE="$COMPUTE_TYPE"

########################################
# PRE-FLIGHT (nothing below touches AWS until all of this passes)
########################################

# A callback is wanted as soon as either id/url variable is present. Both must then be
# there, plus a credential: a pasted command cut off at the wrong line leaves exactly
# these gaps, and finding out after the IAM changes is too late.
CALLBACK_CONFIGURED=0
if [ -n "${LAUNCHPAD_INFRA_ID:-}" ] || [ -n "${LAUNCHPAD_CALLBACK_URL:-}" ]; then
  CALLBACK_CONFIGURED=1
  _cut_off_missing=""
  [ -z "${LAUNCHPAD_INFRA_ID:-}" ] && _cut_off_missing="LAUNCHPAD_INFRA_ID"
  [ -z "${LAUNCHPAD_CALLBACK_URL:-}" ] && _cut_off_missing="LAUNCHPAD_CALLBACK_URL"
  if [ -z "$_cut_off_missing" ] && [ -z "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ] && [ -z "${LAUNCHPAD_API_KEY:-}" ]; then
    _cut_off_missing="LAUNCHPAD_ONBOARDING_TOKEN (or LAUNCHPAD_API_KEY)"
  fi
  if [ -n "$_cut_off_missing" ]; then
    echo "ERROR: ${_cut_off_missing} is not set. Your pasted command looks cut off:" >&2
    echo "       copy it again from the Launchpad dashboard, including every export line." >&2
    exit 1
  fi
  unset _cut_off_missing
  # The payload carries the customer's AWS account id, so plaintext is refused.
  case "$LAUNCHPAD_CALLBACK_URL" in
    https://*) ;;
    http://localhost*|http://127.0.0.1*) ;;
    *)
      echo "ERROR: LAUNCHPAD_CALLBACK_URL must be HTTPS (or localhost for dev)." >&2
      echo "  Got: $LAUNCHPAD_CALLBACK_URL" >&2
      echo "  Your pasted command looks cut off or edited: copy it again from the Launchpad dashboard." >&2
      exit 1
      ;;
  esac
fi

if [ "$MOCK_MODE" != "1" ] && ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: the AWS CLI ('aws') was not found." >&2
  echo "       Easiest fix: run this command in AWS CloudShell (the terminal icon in the AWS" >&2
  echo "       console's top bar), which has it preinstalled. On your own machine, install" >&2
  echo "       AWS CLI v2: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html" >&2
  exit 1
fi
if [ "$CALLBACK_CONFIGURED" = "1" ] && ! command -v curl >/dev/null 2>&1; then
  echo "ERROR: 'curl' was not found, and it is needed to tell Launchpad when setup finishes." >&2
  echo "       Run this command in AWS CloudShell, or install curl and re-run." >&2
  exit 1
fi

# IAM is global; this only gives the AWS CLI a region so it does not prompt for one.
LAUNCHPAD_REGION="${LAUNCHPAD_REGION:-us-east-1}"
export AWS_REGION="$LAUNCHPAD_REGION"

# Use a temp dir + trap so policy JSON files don't pollute PWD on failure / Ctrl-C.
WORK_DIR=$(mktemp -d)
trap _on_exit EXIT

if [ "$MOCK_MODE" = "1" ]; then
  # Dev/mock: the platform mocks AWS server-side, so the script must not touch
  # real AWS. The account id is injected by the dashboard (the infra's code).
  if [ -z "${LAUNCHPAD_ACCOUNT_ID:-}" ]; then
    echo "ERROR: LAUNCHPAD_MOCK=1 requires LAUNCHPAD_ACCOUNT_ID (the infra's AWS account id)." >&2
    exit 1
  fi
  ACCOUNT_ID="$LAUNCHPAD_ACCOUNT_ID"
else
  if ! ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>"$WORK_DIR/sts.err"); then
    echo "ERROR: could not read your AWS identity ('aws sts get-caller-identity' failed):" >&2
    sed 's/^/  /' "$WORK_DIR/sts.err" >&2
    echo "" >&2
    echo "You are probably not logged in, or your session expired. AWS CloudShell is always" >&2
    echo "logged in, so this usually means you are on your own machine: run 'aws sso login'" >&2
    echo "(SSO) or 'aws configure' (access keys), then re-run this same command." >&2
    exit 1
  fi
fi

echo "=========================================="
echo "Launchpad AWS Role Setup"
echo "AWS account:      ${ACCOUNT_ID}"
if [ "$TRUST_MODE" = "web_identity" ]; then
  echo "Trust:            keyless (Launchpad OIDC issuer ${OIDC_ISSUER})"
else
  echo "Platform account: ${TRUSTED_ACCOUNT_ID}"
  echo "Platform user:    ${PLATFORM_USER}"
fi
echo "Region:           none (IAM is global)"
[ "$MOCK_MODE" = "1" ] && echo "Mode:             MOCK (no AWS calls)"
[ "$COMPUTE_TYPE" = "eks" ] && echo "Compute type:     EKS"
echo "=========================================="

# Checked before any IAM call so signing in to the wrong account changes nothing.
if [ -n "${LAUNCHPAD_EXPECTED_ACCOUNT_ID:-}" ] && [ "$LAUNCHPAD_EXPECTED_ACCOUNT_ID" != "$ACCOUNT_ID" ]; then
  echo "ERROR: you are signed in to AWS account ${ACCOUNT_ID} but this infrastructure was" >&2
  echo "       created for account ${LAUNCHPAD_EXPECTED_ACCOUNT_ID}. Switch accounts and re-run the same command." >&2
  echo "       Nothing was changed." >&2
  exit 1
fi

if [ "$MOCK_MODE" = "1" ]; then
  echo "Mock mode: skipping AWS CLI; using account ${ACCOUNT_ID}."
else
  _print_required_permissions
fi

POLICY_ARN="arn:aws:iam::${ACCOUNT_ID}:policy/${POLICY_NAME}"
PLATFORM_PRINCIPAL_ARN=""
if [ -n "$TRUSTED_ACCOUNT_ID" ] && [ -n "$PLATFORM_USER" ]; then
  PLATFORM_PRINCIPAL_ARN="arn:aws:iam::${TRUSTED_ACCOUNT_ID}:user/${PLATFORM_USER}"
fi
OIDC_PROVIDER_ARN=""
[ -n "$OIDC_HOST" ] && OIDC_PROVIDER_ARN="arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${OIDC_HOST}"

########################################
# EXISTING ROLE STATE
########################################

# Two Launchpad infrastructures can land in the same AWS account (Infrastructure.code
# isn't unique) and share this one role. Overwriting the trust policy with only this
# run's ExternalId would revoke AssumeRole for every other infra already trusted on the
# role, forever. Read what's already there (if anything) before we build the new trust
# policy below, so we can merge instead of replace. Same story for which compute types
# the role already serves (`launchpad:compute-types` tag): a role also serving an EKS
# infra must never be narrowed back to the ecs_fargate policy document just because this
# run happens to be for an ecs_fargate infra.
ROLE_EXISTS=0
EXISTING_EXTERNAL_IDS=""
EXISTING_SUBJECTS=""
EXISTING_COMPUTE_TYPES=""
LEGACY_EKS_DETECTED=""

FOREIGN_TRUST_STATEMENTS=0

if [ "$MOCK_MODE" != "1" ] && _iam_exists "iam:GetRole" aws iam get-role --role-name "${ROLE_NAME}"; then
  ROLE_EXISTS=1

  # A CloudFormation-onboarded account owns this role's trust/policy documents through
  # its stack; writing to them out-of-band here (update-assume-role-policy,
  # create-policy-version, etc.) would drift the stack's own view of its resources with
  # no warning until the customer's next stack operation fails. Refuse outright and
  # point at the stack's Update flow instead — the mirror image of the dashboard-side
  # method lock, for a customer who runs this script from a stale bookmark without ever
  # touching the dashboard.
  MANAGED_BY_TAG_QUERY="Role.Tags[?Key=='launchpad:managed-by'].Value | [0]"
  EXISTING_MANAGED_BY=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$MANAGED_BY_TAG_QUERY" --output text)
  [ "$EXISTING_MANAGED_BY" = "None" ] && EXISTING_MANAGED_BY=""
  if [ "$EXISTING_MANAGED_BY" = "cloudformation" ]; then
    echo "ERROR: ${ROLE_NAME} in this AWS account is managed by a CloudFormation stack" >&2
    echo "       (tagged launchpad:managed-by=cloudformation), not this script. Running" >&2
    echo "       this script against it would drift the stack's own view of its" >&2
    echo "       resources. Use the stack's Update flow (or the dashboard's CloudFormation" >&2
    echo "       refresh instructions) to change its policy or trust relationships instead." >&2
    exit 1
  fi

  # --output text flattens whatever shape "sts:ExternalId" is on the wire (a bare
  # string, or a list from a previous multi-infra run) into whitespace-separated
  # tokens. A UUID never contains whitespace, so word-splitting on IFS below recovers
  # the individual ids either way, without jq.
  #
  # Deliberately NOT suppressing errors or falling back to "" here: the role was just
  # confirmed to exist above, so a failure on this read is a real problem (a malformed
  # query, a permissions issue, a throttle) — not evidence of "no existing ExternalIds".
  # Treating it as the latter is exactly the bug this script exists to fix: it would
  # silently proceed to overwrite the trust policy with only this run's id.
  # Keyless runs carry no platform user: the ExternalId statement other infrastructures may
  # still rely on keeps the principal it already names.
  if [ -z "$PLATFORM_PRINCIPAL_ARN" ]; then
    PRINCIPAL_QUERY="Role.AssumeRolePolicyDocument.Statement[?Effect=='Allow' && Action=='sts:AssumeRole'].Principal.AWS | [0]"
    PLATFORM_PRINCIPAL_ARN=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$PRINCIPAL_QUERY" --output text)
    [ "$PLATFORM_PRINCIPAL_ARN" = "None" ] && PLATFORM_PRINCIPAL_ARN=""
  fi
  if [ -n "$PLATFORM_PRINCIPAL_ARN" ]; then
    EXTERNAL_ID_QUERY="Role.AssumeRolePolicyDocument.Statement[?Principal.AWS=='${PLATFORM_PRINCIPAL_ARN}' && Effect=='Allow'].Condition.StringEquals.\"sts:ExternalId\""
    EXISTING_EXTERNAL_IDS=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$EXTERNAL_ID_QUERY" --output text)
    [ "$EXISTING_EXTERNAL_IDS" = "None" ] && EXISTING_EXTERNAL_IDS=""
  fi

  # The keyless statement's subjects (infra:<id>, one per infrastructure on this role), read the
  # same way and for the same reason as the ExternalIds above.
  if [ -n "$OIDC_PROVIDER_ARN" ]; then
    SUBJECT_QUERY="Role.AssumeRolePolicyDocument.Statement[?Principal.Federated=='${OIDC_PROVIDER_ARN}' && Effect=='Allow'].Condition.StringEquals.\"${OIDC_HOST}:sub\""
    EXISTING_SUBJECTS=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$SUBJECT_QUERY" --output text)
    [ "$EXISTING_SUBJECTS" = "None" ] && EXISTING_SUBJECTS=""
  fi

  # Statements naming any other principal are replaced by the update below. Only used for
  # a warning, so a failed or non-numeric read (e.g. a Statement stored as a single object
  # rather than a list) falls back to 0 instead of aborting the run.
  FOREIGN_TRUST_QUERY="length(Role.AssumeRolePolicyDocument.Statement[?Principal.AWS!='${PLATFORM_PRINCIPAL_ARN}' && Principal.Federated!='${OIDC_PROVIDER_ARN}'])"
  FOREIGN_TRUST_STATEMENTS=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$FOREIGN_TRUST_QUERY" --output text 2>/dev/null) || FOREIGN_TRUST_STATEMENTS=0
  case "$FOREIGN_TRUST_STATEMENTS" in
    ''|*[!0-9]*) FOREIGN_TRUST_STATEMENTS=0 ;;
  esac

  # A "+" separator, not "," — IAM tag values only allow letters, digits, spaces, and
  # `_ . : / = + - @` (see the tag-write below); a comma-joined value is rejected by
  # TagRole outright.
  COMPUTE_TYPES_TAG_QUERY="Role.Tags[?Key=='launchpad:compute-types'].Value | [0]"
  EXISTING_COMPUTE_TYPES=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$COMPUTE_TYPES_TAG_QUERY" --output text)
  [ "$EXISTING_COMPUTE_TYPES" = "None" ] && EXISTING_COMPUTE_TYPES=""

  # A role created before this tag existed carries no record of which compute types it
  # already serves — trusting only the tag would let this run's ecs_fargate policy
  # silently replace an already-installed EKS document. Detect EKS independently from
  # the role's live state: the EKS statements in policy.json are the only ones that
  # ever grant an "eks:" action, so finding one in the currently attached policy (or
  # finding the 2h max session duration only an EKS run ever sets) is proof enough on
  # its own, with no dependence on the tag.
  EXISTING_MAX_SESSION=$(aws iam get-role --role-name "${ROLE_NAME}" --query 'Role.MaxSessionDuration' --output text)
  if [ "${EXISTING_MAX_SESSION:-0}" -ge 7200 ] 2>/dev/null; then
    LEGACY_EKS_DETECTED="eks"
  fi
  if [ -z "$LEGACY_EKS_DETECTED" ] && _iam_exists "iam:GetPolicy" aws iam get-policy --policy-arn "${POLICY_ARN}"; then
    # Errors past this point are NOT suppressed: the policy was just confirmed to
    # exist, so a failure reading its document is a real problem (permissions,
    # throttling), not evidence the EKS grant is absent. Assuming "not EKS" on a read
    # failure would silently strip an already-granted infra's EKS access exactly the
    # way the comma-tag and single-ExternalId bugs did.
    CURRENT_DEFAULT_VERSION=$(aws iam get-policy --policy-arn "${POLICY_ARN}" --query 'Policy.DefaultVersionId' --output text)
    CURRENT_POLICY_DOCUMENT=$(aws iam get-policy-version --policy-arn "${POLICY_ARN}" \
      --version-id "${CURRENT_DEFAULT_VERSION}" --query 'PolicyVersion.Document' --output json)
    case "$CURRENT_POLICY_DOCUMENT" in
      *'"eks:'*) LEGACY_EKS_DETECTED="eks" ;;
    esac
  fi
fi

# Prints each non-empty argument exactly once, in first-seen order — used below to
# merge ExternalIds and compute-type tags without a jq dependency.
_dedupe_tokens() {
  local seen=" " token
  for token in "$@"; do
    [ -z "$token" ] && continue
    case "$seen" in
      *" $token "*) continue ;;
    esac
    seen="$seen$token "
    printf '%s\n' "$token"
  done
}

# Word-splitting is intentional here: _dedupe_tokens wants each existing compute type
# as its own positional argument, and none of them ever contain whitespace.
# shellcheck disable=SC2046,SC2086
MERGED_COMPUTE_TYPES=$(_dedupe_tokens $(printf '%s' "$EXISTING_COMPUTE_TYPES" | tr '+' ' ') "$LEGACY_EKS_DETECTED" "$COMPUTE_TYPE")
# Never downgrade: if any infra this role already serves (or this run requests) is EKS,
# install the EKS policy document (a strict superset) and keep the 2h max session — see
# the APPLY IAM section below. A role that only ever serves ecs_fargate infras is
# unaffected.
EFFECTIVE_COMPUTE_TYPE="$COMPUTE_TYPE"
for _served in $MERGED_COMPUTE_TYPES; do
  [ "$_served" = "eks" ] && EFFECTIVE_COMPUTE_TYPE="eks"
done
unset _served
if [ "$EFFECTIVE_COMPUTE_TYPE" != "$COMPUTE_TYPE" ]; then
  echo "Role already serves EKS elsewhere; installing the EKS policy document (superset) instead of ${COMPUTE_TYPE}."
fi
COMPUTE_TYPE="$EFFECTIVE_COMPUTE_TYPE"
# shellcheck disable=SC2086
MERGED_COMPUTE_TYPES_TAG_VALUE=$(printf '%s+' $MERGED_COMPUTE_TYPES)
MERGED_COMPUTE_TYPES_TAG_VALUE="${MERGED_COMPUTE_TYPES_TAG_VALUE%+}"

########################################
# POLICY DOCUMENTS
########################################

# Trust policy statements. Both kinds can sit on one role, because several Launchpad
# infrastructures can share it and each may use a different trust mode:
#   - AssumeRole by the Launchpad platform IAM user, bound by ExternalId (one per infra);
#   - AssumeRoleWithWebIdentity from Launchpad's OIDC issuer (keyless), bound by the token's
#     subject, infra:<id> (one per infra). The subject plays the ExternalId's part.
# The document is written after the generated region below, which defines the keyless binding
# (WEB_IDENTITY_AUDIENCE, WEB_IDENTITY_SUBJECT_PREFIX, WEB_IDENTITY_ACTION) from policy.json.
#
# ExternalId is mandatory by default — without it, anyone in the Launchpad
# platform account who can call sts:AssumeRole could assume this role against
# any customer who reused the same role name. The escape hatch
# (LAUNCHPAD_ALLOW_NO_EXTERNAL_ID=1) exists only for advanced/manual setups
# that wire their own ExternalId out-of-band.
NO_EXTERNAL_ID=0
TRUST_EXTERNAL_IDS=""
if [ "$TRUST_MODE" = "web_identity" ]; then
  # This infrastructure's own ExternalId stays until Launchpad confirms the keyless trust works
  # (the callback below); it is removed right after. Other infrastructures' ids are untouched.
  TRUST_EXTERNAL_IDS="$EXISTING_EXTERNAL_IDS"
elif [ -n "$ASSUME_EXTERNAL_ID" ]; then
  # shellcheck disable=SC2086
  TRUST_EXTERNAL_IDS=$(_dedupe_tokens $EXISTING_EXTERNAL_IDS "$ASSUME_EXTERNAL_ID")
elif [ "${LAUNCHPAD_ALLOW_NO_EXTERNAL_ID:-0}" = "1" ]; then
  echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  echo "!! WARNING: LAUNCHPAD_ALLOW_NO_EXTERNAL_ID=1 is set.            !!"
  echo "!! Trust policy will NOT enforce sts:ExternalId.                !!"
  echo "!! This weakens cross-account assume-role protection — do this  !!"
  echo "!! ONLY for advanced/manual setups that bind ExternalId         !!"
  echo "!! elsewhere. NOT RECOMMENDED for the standard onboarding flow. !!"
  echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  NO_EXTERNAL_ID=1
else
  echo "ERROR: ExternalId is required. Set LAUNCHPAD_INFRA_ID (preferred — the" >&2
  echo "       dashboard injects it), or LAUNCHPAD_EXTERNAL_ID." >&2
  echo "       For advanced / manual setup that wires ExternalId out-of-band," >&2
  echo "       set LAUNCHPAD_ALLOW_NO_EXTERNAL_ID=1 (must be literally \"1\";" >&2
  echo "       values like \"true\" / \"yes\" are NOT accepted; NOT RECOMMENDED)." >&2
  exit 1
fi

# Always a JSON list ("any-of"), even for a single value: a customer with one infra sees the
# same shape a second infra grows into, so a later refresh never switches representations.
_json_list() {
  local out="" token
  for token in "$@"; do
    out="${out}\"${token}\","
  done
  printf '[%s]' "${out%,}"
}

# $1: ExternalIds to trust, $2: keyless subjects to trust (whitespace separated).
_write_trust_policy() {
  local statements="" external_ids subjects
  # shellcheck disable=SC2086
  external_ids=$(_json_list $1)
  # shellcheck disable=SC2086
  subjects=$(_json_list $2)
  if [ -n "$1" ]; then
    statements="{
      \"Effect\": \"Allow\",
      \"Principal\": { \"AWS\": \"${PLATFORM_PRINCIPAL_ARN}\" },
      \"Action\": \"sts:AssumeRole\",
      \"Condition\": { \"StringEquals\": { \"sts:ExternalId\": ${external_ids} } }
    }"
  elif [ "$NO_EXTERNAL_ID" = "1" ]; then
    statements="{
      \"Effect\": \"Allow\",
      \"Principal\": { \"AWS\": \"${PLATFORM_PRINCIPAL_ARN}\" },
      \"Action\": \"sts:AssumeRole\"
    }"
  fi
  if [ -n "$2" ]; then
    statements="${statements:+$statements,
    }{
      \"Effect\": \"Allow\",
      \"Principal\": { \"Federated\": \"${OIDC_PROVIDER_ARN}\" },
      \"Action\": \"${WEB_IDENTITY_ACTION}\",
      \"Condition\": { \"StringEquals\": {
        \"${OIDC_HOST}:aud\": \"${WEB_IDENTITY_AUDIENCE}\",
        \"${OIDC_HOST}:sub\": ${subjects}
      } }
    }"
  fi
  if [ -z "$statements" ]; then
    echo "ERROR: the trust policy would trust nobody; nothing was changed." >&2
    exit 1
  fi
  printf '{\n  "Version": "2012-10-17",\n  "Statement": [\n    %s\n  ]\n}\n' "$statements" > "$WORK_DIR/trust-policy.json"
}

# Everything between the markers below is generated — edit the source file, then run
#   python deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/generate.py --write
# A hand-edit here fails CI, because a policy that disagrees with the one documented to
# the customer's security reviewer is worse than either copy alone.
# BEGIN GENERATED: deployment policy — source: deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json
# Permissions granted to Launchpad in YOUR account:
# - ec2/ecs/elb/ecr/logs: deploy and manage container infrastructure
# - s3: terraform state bucket + application asset storage
# - dynamodb: terraform state lock table
# - rds/elasticache/secretsmanager: create and manage managed databases you provision
#   and the credentials Launchpad injects into your containers
# - iam:*: create execution roles for ECS tasks. This grant is account-wide — the
#   launchpad-* role naming is a convention, not an enforced boundary
# - kms:*: encrypt state bucket and secrets
# - ce:GetCostAndUsage/ce:ListCostAllocationTags/ce:UpdateCostAllocationTagsStatus:
#   read your Cost Explorer data grouped by the launchpad:app/launchpad:infra tags, and
#   activate those tags for cost allocation. Cost Explorer actions carry no
#   resource-level permissions in AWS's IAM model, so this is account-wide financial
#   visibility covering spend unrelated to Launchpad, not scoped to Launchpad-created
#   resources — and organization-wide if the account you run this in is an AWS
#   Organizations management (payer) account, since Cost Explorer there also covers
#   every linked member account. UpdateCostAllocationTagsStatus fails harmlessly in an
#   AWS Organizations member account — only the payer account can activate cost
#   allocation tags there — and Launchpad reports infra-level-only attribution in that case
# - eks (only granted when LAUNCHPAD_COMPUTE_TYPE=eks): create and manage the
#   customer's EKS cluster, access entries, addons, and node groups named infra-*
# - eks Deny (only granted when LAUNCHPAD_COMPUTE_TYPE=eks): blocks EKS access-entry
#   and access-policy management, and DescribeCluster, outside resources named
#   infra-*, as a defense-in-depth backstop; the iam:* grant above means this is
#   not a hard containment boundary
# - acm:RequestCertificate (v4, TLS activation): only when the request is tagged
#   aws:RequestTag/ManagedBy=launchpad, so a certificate this account did not ask
#   Launchpad to manage can never be requested under this grant
# - acm:DescribeCertificate/ListCertificates/ListTagsForCertificate: read certificate
#   state and validation records to poll issuance and to find an existing tagged
#   certificate for reuse
# - acm:AddTagsToCertificate: only when the call's own tags are exactly
#   ManagedBy=launchpad (aws:RequestTag + aws:TagKeys), so this grant can never be used
#   to attach an unrelated tag value or an extra tag key. It CANNOT be restricted to
#   only certificates Launchpad itself created — aws:RequestTag governs the tags being
#   set, not which existing resource is targeted, and ACM has no aws:ResourceTag-style
#   condition usable here without already having the tag. In practice this is
#   defense-in-depth, not a hard boundary: the iam:* grant above already lets this role
#   do far more than tag a certificate, so a compromised role could reach the same
#   outcome other ways regardless of this condition
# - acm:DeleteCertificate: only when aws:ResourceTag/ManagedBy=launchpad — this account
#   cannot delete a certificate it did not let Launchpad tag as its own. No new
#   elasticloadbalancing actions were needed: elasticloadbalancing:* above already
#   covers the 443 listener and per-app host-header rules
# - cloudwatch:GetMetricData (v5, per-app metrics): read CPU/memory/request/latency
#   metrics for dashboards. Cloudwatch metric reads carry no resource-level permissions
#   in AWS's IAM model, so this is account-wide read access to every CloudWatch metric,
#   not scoped to Launchpad-created resources. No new elasticloadbalancing actions were
#   needed: elasticloadbalancing:* above already covers DescribeTargetGroups/DescribeTags
# - tag:GetResources (v6, Nuke infrastructure verification): list every resource carrying
#   the launchpad:infra tag so a nuke run can confirm nothing Launchpad-tagged is left in
#   your account. Read-only and carries no resource-level permissions in AWS's IAM model.
#   Every delete action a nuke run needs (codebuild:DeleteProject, iam:DeleteRole,
#   logs:DeleteLogGroup, ec2:DeleteSecurityGroup, rds:DeleteDBSnapshot, s3 bucket
#   empty+delete, dynamodb:DeleteTable, ecr:DeleteRepository,
#   ecs:DeleteTaskDefinitions, ...) is already covered by the service-wide grants above —
#   this is the only action nuke needed that wasn't
# - eks podidentityassociation (v7, only granted when LAUNCHPAD_COMPUTE_TYPE=eks):
#   Update/Delete/TagResource on a pod identity association, scoped to associations on
#   infra-* clusters, so the amazon-cloudwatch-observability add-on's CloudWatch Agent
#   can assume an IAM role instead of static credentials. eks:CreatePodIdentityAssociation
#   authorizes against the cluster resource, not the (not-yet-existing) association, so
#   it was already covered by the cluster/infra-* resource grant above; TagResource is
#   needed because Terraform's provider-level default_tags applies tags to a new
#   association the same way it does every other resource.
#   eks:DescribePodIdentityAssociation/ListPodIdentityAssociations reads were already
#   covered by eks:Describe*/eks:List* above (unrestricted resource); CreateAddon on the
#   add-on itself was already covered by the addon/infra-*/* and cluster/infra-*
#   resource grants
# - codebuild:BatchGetProjects/DeleteProject (narrowed in v8, platform-side builds):
#   Launchpad now builds every image on its own infrastructure, never inside your
#   account, so no new infrastructure creates a CodeBuild project. These two actions
#   stay only so Nuke can find and delete a per-infra project from before that change;
#   create/start/build actions (codebuild:CreateProject/UpdateProject/StartBuild/
#   BatchGetBuilds) are dropped since nothing in your account needs them anymore
# - codebuild create/update/start/stop/read on project/infra-* (v11, in-account builds):
#   every image is built inside your account again, by one CodeBuild project per
#   infrastructure that Launchpad's Terraform creates (infra-<id>-build). Its service
#   role may only read that infrastructure's source bucket, write its log group and push
#   to its ECR repository; Launchpad needs no AWS account of its own to build. The grant
#   is scoped to infra-* project names, not account-wide. The v8 BatchGetProjects/
#   DeleteProject grant above stays for Nuke's cleanup of pre-v8 projects
# - cloudformation:Describe*/Get*/*ChangeSet/UpdateStack (v9, CloudFormation onboarding):
#   an explicit action list, not cloudformation:*, even though the iam:* grant above
#   already dominates it as a trust boundary — this policy is what a customer's
#   security reviewer reads, and cloudformation:* on stack/*/* reads as "Launchpad can
#   delete any CloudFormation stack in my account", which it cannot do: DeleteStack,
#   CreateStack, and ExecuteChangeSet are deliberately excluded. Launchpad never calls
#   DeleteStack on its own stack (it would detach/delete its own IAM permissions
#   mid-teardown; see plan/F8-cloudformation-onboarding.md's "last-infra teardown"
#   section) and never calls CreateStack (a customer's quick-create click does) or
#   ExecuteChangeSet (a customer always reviews and applies a widening change set
#   themselves). Account- and stack-name-wildcarded (stack/*/*) by design — the
#   quick-create link lets the customer rename the suggested stack before creating it,
#   so narrowing this grant to a literal stack name would be unenforceable. Granted
#   actions are exactly what the verify/refresh (ticket 3) and nuke (ticket 6) flows
#   call: DescribeStacks (verify's best-effort stack read, nuke's poll-to-terminal),
#   DescribeStackEvents/DescribeStackResources (diagnosing a stuck update),
#   GetTemplate/GetTemplateSummary (reading the currently applied template),
#   CreateChangeSet/DescribeChangeSet/ListChangeSets/DeleteChangeSet (the refresh
#   flow's change-set review link), and UpdateStack (nuke's non-last-infra ExternalIds
#   narrowing)
# - v10: adds the ec2 (Docker host) document, identical to the base: its instance, security group, Elastic IP, host role, instance profile and ECR repository fall under the existing ec2:*, iam:* and ecr:* grants. ecs_fargate and eks documents are unchanged, so their infrastructures are not flagged.
# - v12: app URLs, DNS and TLS live in your account. cloudfront distribution actions (distribution/* only) put an HTTPS CloudFront URL (d<id>.cloudfront.net) in front of your load balancer, and per-domain distributions serve custom domains with an ACM certificate in us-east-1 (the existing launchpad-tagged acm grants). The managed cache/origin-request policies are read, never created. route53: when a custom domain falls in a hosted zone of yours, Launchpad writes its ACM validation, ownership and alias/CNAME records there; ChangeResourceRecordSets is limited to CNAME, TXT, A and AAAA records. Without a matching zone the records are shown for you to add.
# - v13: keyless trust. The role can trust Launchpad's OIDC issuer (sts:AssumeRoleWithWebIdentity) instead of a Launchpad IAM user, only for tokens with aud sts.amazonaws.com and sub infra:<your infrastructure id> (web_identity_trust). That is the trust policy; the grants in every document are unchanged, so no infrastructure is flagged.
# Review before running. To narrow scope, edit launchpad-policy.json before this script runs.
POLICY_VERSION=13
# Keyless trust binding: Launchpad's tokens carry exactly this audience and subject prefix.
WEB_IDENTITY_AUDIENCE="sts.amazonaws.com"
WEB_IDENTITY_SUBJECT_PREFIX="infra:"
WEB_IDENTITY_ACTION="sts:AssumeRoleWithWebIdentity"
case "$COMPUTE_TYPE" in
  ecs_fargate|ec2)
    cat > "$WORK_DIR/launchpad-policy.json" <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "ec2:*",
        "ecs:*",
        "elasticloadbalancing:*",
        "ecr:*",
        "logs:*",
        "s3:*",
        "dynamodb:*",
        "codebuild:BatchGetProjects",
        "codebuild:DeleteProject",
        "rds:*",
        "elasticache:*",
        "secretsmanager:*"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "iam:*",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "kms:*",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ce:GetCostAndUsage",
        "ce:UpdateCostAllocationTagsStatus",
        "ce:ListCostAllocationTags"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "acm:RequestCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/ManagedBy": "launchpad"
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": [
        "acm:DescribeCertificate",
        "acm:ListCertificates",
        "acm:ListTagsForCertificate"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "acm:AddTagsToCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/ManagedBy": "launchpad"
        },
        "ForAllValues:StringEquals": {
          "aws:TagKeys": [
            "ManagedBy"
          ]
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": "acm:DeleteCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/ManagedBy": "launchpad"
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": "cloudwatch:GetMetricData",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "tag:GetResources",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudformation:DescribeStacks",
        "cloudformation:DescribeStackEvents",
        "cloudformation:DescribeStackResources",
        "cloudformation:GetTemplate",
        "cloudformation:GetTemplateSummary",
        "cloudformation:CreateChangeSet",
        "cloudformation:DescribeChangeSet",
        "cloudformation:ListChangeSets",
        "cloudformation:DeleteChangeSet",
        "cloudformation:UpdateStack"
      ],
      "Resource": "arn:aws:cloudformation:*:*:stack/*/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "codebuild:CreateProject",
        "codebuild:UpdateProject",
        "codebuild:DeleteProject",
        "codebuild:BatchGetProjects",
        "codebuild:StartBuild",
        "codebuild:StopBuild",
        "codebuild:BatchGetBuilds"
      ],
      "Resource": "arn:aws:codebuild:*:*:project/infra-*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudfront:CreateDistribution",
        "cloudfront:GetDistribution",
        "cloudfront:GetDistributionConfig",
        "cloudfront:UpdateDistribution",
        "cloudfront:DeleteDistribution",
        "cloudfront:TagResource",
        "cloudfront:UntagResource",
        "cloudfront:ListTagsForResource"
      ],
      "Resource": "arn:aws:cloudfront::*:distribution/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudfront:ListDistributions",
        "cloudfront:ListCachePolicies",
        "cloudfront:GetCachePolicy",
        "cloudfront:ListOriginRequestPolicies",
        "cloudfront:GetOriginRequestPolicy"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "route53:ListHostedZones",
        "route53:ListHostedZonesByName",
        "route53:GetHostedZone",
        "route53:ListResourceRecordSets",
        "route53:GetChange"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "route53:ChangeResourceRecordSets"
      ],
      "Resource": "arn:aws:route53:::hostedzone/*",
      "Condition": {
        "ForAllValues:StringEquals": {
          "route53:ChangeResourceRecordSetsRecordTypes": [
            "CNAME",
            "TXT",
            "A",
            "AAAA"
          ]
        }
      }
    }
  ]
}
EOF
    ;;
  eks)
    cat > "$WORK_DIR/launchpad-policy.eks.json" <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "ec2:*",
        "ecs:*",
        "elasticloadbalancing:*",
        "ecr:*",
        "logs:*",
        "s3:*",
        "dynamodb:*",
        "codebuild:BatchGetProjects",
        "codebuild:DeleteProject",
        "rds:*",
        "elasticache:*",
        "secretsmanager:*"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "iam:*",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "kms:*",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ce:GetCostAndUsage",
        "ce:UpdateCostAllocationTagsStatus",
        "ce:ListCostAllocationTags"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "acm:RequestCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/ManagedBy": "launchpad"
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": [
        "acm:DescribeCertificate",
        "acm:ListCertificates",
        "acm:ListTagsForCertificate"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "acm:AddTagsToCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestTag/ManagedBy": "launchpad"
        },
        "ForAllValues:StringEquals": {
          "aws:TagKeys": [
            "ManagedBy"
          ]
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": "acm:DeleteCertificate",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:ResourceTag/ManagedBy": "launchpad"
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": "cloudwatch:GetMetricData",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "tag:GetResources",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudformation:DescribeStacks",
        "cloudformation:DescribeStackEvents",
        "cloudformation:DescribeStackResources",
        "cloudformation:GetTemplate",
        "cloudformation:GetTemplateSummary",
        "cloudformation:CreateChangeSet",
        "cloudformation:DescribeChangeSet",
        "cloudformation:ListChangeSets",
        "cloudformation:DeleteChangeSet",
        "cloudformation:UpdateStack"
      ],
      "Resource": "arn:aws:cloudformation:*:*:stack/*/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "codebuild:CreateProject",
        "codebuild:UpdateProject",
        "codebuild:DeleteProject",
        "codebuild:BatchGetProjects",
        "codebuild:StartBuild",
        "codebuild:StopBuild",
        "codebuild:BatchGetBuilds"
      ],
      "Resource": "arn:aws:codebuild:*:*:project/infra-*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudfront:CreateDistribution",
        "cloudfront:GetDistribution",
        "cloudfront:GetDistributionConfig",
        "cloudfront:UpdateDistribution",
        "cloudfront:DeleteDistribution",
        "cloudfront:TagResource",
        "cloudfront:UntagResource",
        "cloudfront:ListTagsForResource"
      ],
      "Resource": "arn:aws:cloudfront::*:distribution/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudfront:ListDistributions",
        "cloudfront:ListCachePolicies",
        "cloudfront:GetCachePolicy",
        "cloudfront:ListOriginRequestPolicies",
        "cloudfront:GetOriginRequestPolicy"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "route53:ListHostedZones",
        "route53:ListHostedZonesByName",
        "route53:GetHostedZone",
        "route53:ListResourceRecordSets",
        "route53:GetChange"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "route53:ChangeResourceRecordSets"
      ],
      "Resource": "arn:aws:route53:::hostedzone/*",
      "Condition": {
        "ForAllValues:StringEquals": {
          "route53:ChangeResourceRecordSetsRecordTypes": [
            "CNAME",
            "TXT",
            "A",
            "AAAA"
          ]
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": [
        "eks:CreateCluster",
        "eks:List*",
        "eks:Describe*"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "eks:*",
      "Resource": [
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:cluster/infra-*",
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:access-entry/infra-*/*",
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:addon/infra-*/*",
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:nodegroup/infra-*/*",
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:podidentityassociation/infra-*/*"
      ]
    },
    {
      "Effect": "Deny",
      "Action": [
        "eks:*AccessEntr*",
        "eks:*AccessPolic*",
        "eks:DescribeCluster"
      ],
      "NotResource": [
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:cluster/infra-*",
        "arn:aws:eks:*:__LAUNCHPAD_ACCOUNT_ID__:access-entry/infra-*/*"
      ]
    }
  ]
}
EOF
    # __LAUNCHPAD_ACCOUNT_ID__ is a literal placeholder substituted here, not a
    # shell variable; the heredoc above stays quoted so an IAM action can never be
    # read as a shell expansion.
    sed "s/__LAUNCHPAD_ACCOUNT_ID__/${ACCOUNT_ID}/g" "$WORK_DIR/launchpad-policy.eks.json" > "$WORK_DIR/launchpad-policy.json"
    ;;
  *)
    echo "ERROR: unknown LAUNCHPAD_COMPUTE_TYPE '${COMPUTE_TYPE}' (expected one of \"ecs_fargate\", \"ec2\", \"eks\")." >&2
    exit 1
    ;;
esac
# END GENERATED

TRUST_SUBJECTS="$EXISTING_SUBJECTS"
THIS_SUBJECT=""
if [ "$TRUST_MODE" = "web_identity" ]; then
  THIS_SUBJECT="${WEB_IDENTITY_SUBJECT_PREFIX}${LAUNCHPAD_INFRA_ID}"
  # shellcheck disable=SC2086
  TRUST_SUBJECTS=$(_dedupe_tokens $EXISTING_SUBJECTS "$THIS_SUBJECT")
fi
_write_trust_policy "$TRUST_EXTERNAL_IDS" "$TRUST_SUBJECTS"

########################################
# APPLY IAM (idempotent; skipped in mock mode)
########################################

if [ "$MOCK_MODE" = "1" ]; then
  echo "Mock mode: skipping IAM role/policy changes."
else
  if [ "$TRUST_MODE" = "web_identity" ]; then
    # The role's trust names this provider, so it must exist first. No thumbprint: IAM verifies
    # the issuer's TLS certificate against its trusted root CAs and fetches a thumbprint itself.
    echo "Ensuring IAM OIDC identity provider for ${OIDC_ISSUER}..."
    if _iam_exists "iam:GetOpenIDConnectProvider" aws iam get-open-id-connect-provider \
        --open-id-connect-provider-arn "${OIDC_PROVIDER_ARN}"; then
      if ! OIDC_OUT=$(aws iam add-client-id-to-open-id-connect-provider \
          --open-id-connect-provider-arn "${OIDC_PROVIDER_ARN}" --client-id "${WEB_IDENTITY_AUDIENCE}" 2>&1); then
        _abort_aws "iam:AddClientIDToOpenIDConnectProvider" "$OIDC_OUT"
      fi
    else
      if ! OIDC_OUT=$(aws iam create-open-id-connect-provider --url "${OIDC_ISSUER}" \
          --client-id-list "${WEB_IDENTITY_AUDIENCE}" \
          --tags Key=launchpad:managed-by,Value=create_aws_role.sh 2>&1); then
        _abort_aws "iam:CreateOpenIDConnectProvider" "$OIDC_OUT"
      fi
    fi
  fi
  echo "Ensuring IAM role..."
  if [ "$ROLE_EXISTS" = "1" ]; then
    # A re-run with a new/merged ExternalId list (or a rotated platform principal) must
    # land on the existing role, otherwise the backend's AssumeRole (which always sends
    # ExternalId) fails with AccessDenied for every infra trusted on it.
    echo "Role exists; refreshing trust policy..."
    if [ "$FOREIGN_TRUST_STATEMENTS" -gt 0 ]; then
      echo "WARNING: the existing trust policy has ${FOREIGN_TRUST_STATEMENTS} statement(s) that do not name the Launchpad platform" >&2
      echo "         principal. They are being REPLACED and the old policy is not saved. If another" >&2
      echo "         tool or team relies on this role, stop now (Ctrl-C) and check before continuing." >&2
    fi
    aws iam update-assume-role-policy \
      --role-name "${ROLE_NAME}" \
      --policy-document file://"$WORK_DIR/trust-policy.json"
    if [ "$COMPUTE_TYPE" = "eks" ]; then
      # An EKS cluster apply can outlive a 1h STS session; ECS-only roles keep the
      # default. Only ever raised, never lowered back down on a later ecs_fargate-only
      # run — see EFFECTIVE_COMPUTE_TYPE above.
      echo "Raising role max session duration to 2h (EKS)..."
      aws iam update-role \
        --role-name "${ROLE_NAME}" \
        --max-session-duration 7200
    fi
  else
    echo "Creating IAM role..."
    if [ "$COMPUTE_TYPE" = "eks" ]; then
      aws iam create-role \
        --role-name "${ROLE_NAME}" \
        --assume-role-policy-document file://"$WORK_DIR/trust-policy.json" \
        --max-session-duration 7200
    else
      aws iam create-role \
        --role-name "${ROLE_NAME}" \
        --assume-role-policy-document file://"$WORK_DIR/trust-policy.json"
    fi
  fi

  # Records which compute types this role serves so a later run for a different infra
  # (possibly a different compute type) can compute the same union again next time.
  # Two IAM constraints, both hard failures if violated:
  #   - --tags must be given as JSON, not the `Key=...,Value=...` shorthand: the
  #     shorthand parser splits on every comma, so a union value would be misread as a
  #     second key/value pair (or rejected outright) instead of one tag value.
  #   - the tag VALUE itself may only contain letters, digits, spaces, and
  #     `_ . : / = + - @` — a comma is rejected by TagRole with ValidationError even
  #     inside a syntactically valid JSON string, which is why the value is "+"-joined
  #     above, not comma-joined.
  echo "Tagging role with served compute types (${MERGED_COMPUTE_TYPES_TAG_VALUE})..."
  aws iam tag-role \
    --role-name "${ROLE_NAME}" \
    --tags "[{\"Key\": \"launchpad:compute-types\", \"Value\": \"${MERGED_COMPUTE_TYPES_TAG_VALUE}\"}]"

  echo "Ensuring deployment policy (latest permissions)..."
  if _iam_exists "iam:GetPolicy" aws iam get-policy --policy-arn "${POLICY_ARN}"; then
    DEFAULT_VERSION=$(aws iam get-policy --policy-arn "${POLICY_ARN}" --query 'Policy.DefaultVersionId' --output text)

    # IAM allows at most 5 versions per managed policy. Prune oldest non-default
    # versions down to 4 before creating so a re-run never fails at the limit.
    VERSION_COUNT=$(aws iam list-policy-versions --policy-arn "${POLICY_ARN}" \
      --query 'length(Versions)' --output text)
    if [ "${VERSION_COUNT}" -ge 5 ]; then
      echo "Policy has ${VERSION_COUNT} versions (IAM max is 5); pruning oldest non-default..."
      for OLD_VERSION in $(aws iam list-policy-versions --policy-arn "${POLICY_ARN}" \
          --query 'Versions[?IsDefaultVersion==`false`].VersionId' --output text); do
        VERSION_COUNT=$(aws iam list-policy-versions --policy-arn "${POLICY_ARN}" \
          --query 'length(Versions)' --output text)
        [ "${VERSION_COUNT}" -lt 5 ] && break
        echo "Deleting policy version ${OLD_VERSION}..."
        aws iam delete-policy-version --policy-arn "${POLICY_ARN}" --version-id "${OLD_VERSION}"
      done
    fi

    echo "Publishing new policy version..."
    aws iam create-policy-version \
      --policy-arn "${POLICY_ARN}" \
      --policy-document file://"$WORK_DIR/launchpad-policy.json" \
      --set-as-default
    echo "Deleting previous policy version ${DEFAULT_VERSION}..."
    aws iam delete-policy-version \
      --policy-arn "${POLICY_ARN}" \
      --version-id "${DEFAULT_VERSION}"
  else
    echo "Creating deployment policy..."
    aws iam create-policy \
      --policy-name "${POLICY_NAME}" \
      --policy-document file://"$WORK_DIR/launchpad-policy.json"
  fi

  echo "Attaching policy to role..."
  # attach-role-policy is already idempotent in IAM (re-attaching succeeds silently), so
  # any error here is real: most often AccessDenied, which would leave a role with no
  # permissions at all.
  if ! ATTACH_OUT=$(aws iam attach-role-policy \
      --role-name "${ROLE_NAME}" \
      --policy-arn "${POLICY_ARN}" 2>&1); then
    _abort_aws "iam:AttachRolePolicy" "$ATTACH_OUT"
  fi

  echo ""
  echo "Role ARN: arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"
fi

echo ""
if [ "$MOCK_MODE" = "1" ]; then
    echo "Mock mode: no IAM role or policy was created in AWS account ${ACCOUNT_ID}."
else
    echo "IAM role and policy are in place in AWS account ${ACCOUNT_ID}."
fi

########################################
# CALLBACK
########################################

_print_success_banner() {
  echo ""
  echo "=========================================="
  echo "Launchpad Role Setup Complete"
  echo "=========================================="
}

_print_next_steps() {
  local minutes="5-10"
  [ "$REQUESTED_COMPUTE_TYPE" = "eks" ] && minutes="15-20"
  echo ""
  echo "Next steps:"
  echo "  1. Return to the Launchpad dashboard."
  echo "  2. The infrastructure page shows Provisioning within a few seconds."
  if [ "$MOCK_MODE" = "1" ]; then
    echo "  3. Provisioning is simulated in demo mode and finishes within seconds. Nothing was created in AWS."
  else
    echo "  3. Provisioning takes about ${minutes} minutes. Nothing more to do in AWS."
  fi
}

_explain_callback_failure() {
  local code="$1" body="$2" wait_s
  echo "" >&2
  echo "ERROR: Launchpad did not accept the ${CALLBACK_KIND} callback (HTTP ${code})." >&2
  [ "$MOCK_MODE" = "1" ] || echo "       Your IAM role and policy are already in place; only the notification failed." >&2
  case "$body" in
    *platform_aws_not_configured*|*demo_infrastructure*|*mock_script_rejected*)
      echo "       $(printf '%s' "$body" | sed -n 's/.*"error"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')" >&2
      return
      ;;
  esac
  case "$code" in
    000)
      echo "       Could not reach ${LAUNCHPAD_CALLBACK_URL} (network, proxy, or firewall)." >&2
      echo "       Check your connection, then re-run the same command." >&2
      ;;
    403|401)
      case "$body" in
        *"AssumeRole failed"*)
          wait_s=$(printf '%s' "$body" | sed -n 's/.*"retry_after_seconds"[^0-9]*\([0-9][0-9]*\).*/\1/p')
          echo "       Launchpad could not assume the role yet; IAM changes can take a moment to propagate." >&2
          echo "       Wait ${wait_s:-30} seconds, then re-run the same command." >&2
          ;;
        *"expired"*|*"already used"*|*"Invalid onboarding token"*|*"No onboarding token"*)
          echo "       The onboarding token is expired, already used, or does not match." >&2
          echo "       Open the infrastructure page in the Launchpad dashboard, click Show setup command," >&2
          echo "       and run the new command." >&2
          ;;
        *"account ID does not match"*)
          echo "       Launchpad could not match this infrastructure to AWS account ${ACCOUNT_ID}, the account" >&2
          echo "       you are signed in to${LAUNCHPAD_EXPECTED_ACCOUNT_ID:+ (it was created for account ${LAUNCHPAD_EXPECTED_ACCOUNT_ID})}." >&2
          echo "       Switch to the account named on the infrastructure page and re-run the command." >&2
          ;;
        *"API key"*|*"Invalid"*|*"nauthorized"*)
          echo "       Your script API key was rejected (issuing a new key revokes the old one)." >&2
          echo "       Open the infrastructure page, choose Refresh policy, generate a new key, and run the new command." >&2
          ;;
        *)
          echo "       Response: ${body}" >&2
          ;;
      esac
      ;;
    429)
      echo "       Too many attempts. Wait a few minutes, then re-run the same command." >&2
      ;;
    5??)
      echo "       Launchpad had a problem on its side. Wait a minute, then re-run the same command." >&2
      echo "       Response: ${body}" >&2
      ;;
    *)
      echo "       Response: ${body}" >&2
      ;;
  esac
}

# Launchpad has now assumed the role with the keyless trust (it refuses the callback otherwise),
# so this infrastructure's old ExternalId is no longer needed. A failure here only leaves the old
# trust in place: the keyless trust already works, so it warns instead of failing the run.
_drop_migrated_external_id() {
  local remaining="" id
  [ "$TRUST_MODE" = "web_identity" ] && [ "$MOCK_MODE" != "1" ] || return 0
  case " $(printf '%s ' $TRUST_EXTERNAL_IDS)" in
    *" ${LAUNCHPAD_INFRA_ID} "*) ;;
    *) return 0 ;;
  esac
  for id in $TRUST_EXTERNAL_IDS; do
    [ "$id" = "$LAUNCHPAD_INFRA_ID" ] || remaining="$remaining $id"
  done
  _write_trust_policy "${remaining# }" "$TRUST_SUBJECTS"
  if aws iam update-assume-role-policy --role-name "${ROLE_NAME}" \
      --policy-document file://"$WORK_DIR/trust-policy.json" >/dev/null 2>"$WORK_DIR/drop.err"; then
    echo "Removed this infrastructure's old ExternalId trust; Launchpad now uses keyless trust only."
  else
    echo "WARNING: could not remove this infrastructure's old ExternalId from the trust policy:" >&2
    sed 's/^/  /' "$WORK_DIR/drop.err" >&2
    echo "         Keyless trust works; re-run this command later to tidy it up." >&2
  fi
}

# Manual runs (no dashboard-generated variables) just configure IAM.
if [ "$CALLBACK_CONFIGURED" != "1" ]; then
  _print_success_banner
  echo ""
  echo "LAUNCHPAD_INFRA_ID and LAUNCHPAD_CALLBACK_URL are not set; skipping the callback."
  echo "If you ran this manually, trigger onboarding from the Launchpad dashboard."
  exit 0
fi

RESP_FILE="$WORK_DIR/callback_resp"

# curl -w prints 000 itself when it cannot connect, so a failing curl must not also
# echo one. -f is left off: it would drop the response body we show on a 4xx.
if [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ]; then
  CALLBACK_KIND="onboarding"
  echo "Notifying Launchpad (onboarding) at ${LAUNCHPAD_CALLBACK_URL}..."
  CALLBACK_HTTP_CODE=$(curl -sS -o "$RESP_FILE" -w "%{http_code}" \
    --connect-timeout 5 --max-time 30 \
    -X POST "${LAUNCHPAD_CALLBACK_URL}" \
    -H 'Content-Type: application/json' \
    -d "{\"infra_id\":\"${LAUNCHPAD_INFRA_ID}\",\"account_id\":\"${ACCOUNT_ID}\",\"onboarding_token\":\"${LAUNCHPAD_ONBOARDING_TOKEN}\",\"policy_version\":${POLICY_VERSION},\"trust_mode\":\"${TRUST_MODE}\",\"mock\":${MOCK_JSON}}") || true
  # 202 = provisioning enqueued, 200 = already queued (idempotent re-run).
  CALLBACK_OK_PATTERN="200|202"
else
  CALLBACK_KIND="policy-refresh"
  echo "Reporting policy refresh to Launchpad at ${LAUNCHPAD_CALLBACK_URL}..."
  if [ "$MOCK_MODE" = "1" ]; then
    CALLER_ARN="arn:aws:iam::${ACCOUNT_ID}:user/mock"
  else
    CALLER_ARN=$(aws sts get-caller-identity --query Arn --output text)
  fi
  CALLBACK_HTTP_CODE=$(curl -sS -o "$RESP_FILE" -w "%{http_code}" \
    --connect-timeout 5 --max-time 15 \
    -X POST "$LAUNCHPAD_CALLBACK_URL" \
    -H "Content-Type: application/json" \
    -H "X-API-Key: ${LAUNCHPAD_API_KEY}" \
    -d "{\"infra_id\":\"${LAUNCHPAD_INFRA_ID}\",\"account_id\":\"${ACCOUNT_ID}\",\"caller_arn\":\"${CALLER_ARN}\",\"script\":\"create_aws_role.sh\",\"role_name\":\"${ROLE_NAME}\",\"policy_arn\":\"${POLICY_ARN}\",\"policy_version\":${POLICY_VERSION},\"trust_mode\":\"${TRUST_MODE}\",\"mock\":${MOCK_JSON}}") || true
  CALLBACK_OK_PATTERN="200|201|202|204"
fi
[ -n "$CALLBACK_HTTP_CODE" ] || CALLBACK_HTTP_CODE="000"
CALLBACK_BODY=$(cat "$RESP_FILE" 2>/dev/null || true)

echo "Callback HTTP status: ${CALLBACK_HTTP_CODE}"

case "|${CALLBACK_OK_PATTERN}|" in
  *"|${CALLBACK_HTTP_CODE}|"*)
    _drop_migrated_external_id
    _print_success_banner
    if [ "$CALLBACK_KIND" = "onboarding" ]; then
      _print_next_steps
    else
      echo ""
      echo "Refresh recorded with Launchpad. Deployments can resume."
    fi
    exit 0
    ;;
esac

_explain_callback_failure "$CALLBACK_HTTP_CODE" "$CALLBACK_BODY"
exit 1

}

main "$@"
