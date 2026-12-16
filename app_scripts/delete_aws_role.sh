#!/bin/bash
set -e

if [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
  cat <<USAGE
Usage: $0

Removes Launchpad's access from YOUR AWS account: detaches and deletes the
LaunchpadDeploymentRole, then deletes the LaunchpadDeploymentPolicy (including any
older non-default versions, which IAM requires before it allows the delete). For keyless
trust it also deletes the IAM OIDC identity provider for Launchpad's issuer, but only one
that create_aws_role.sh created (its launchpad:managed-by tag) and no other role trusts.

Safe to run repeatedly: anything already gone is skipped. It only touches the two
fixed Launchpad names, and it refuses a role that is managed by a CloudFormation stack
(delete the stack instead) or that carries no Launchpad tag (created by an older script).

This does NOT delete resources Launchpad created in the account (VPC, ECS/EKS, load
balancer, ...). Destroy the infrastructure from the Launchpad dashboard first; once the
role is gone Launchpad can no longer clean those up for you.

Environment variables (all optional):
  LAUNCHPAD_EXPECTED_ACCOUNT_ID    Abort unless you are signed in to this AWS account.
  LAUNCHPAD_ASSUME_YES             Set to "1" to skip the typed account-id confirmation.
  LAUNCHPAD_DELETE_UNTAGGED        Set to "1" to also remove a role that has no Launchpad tag.
  LAUNCHPAD_OIDC_ISSUER            Launchpad's issuer (https origin), to find its OIDC provider when
                                   the role is already gone.
USAGE
  exit 0
fi

# Everything lives in main, called on the last line, so a truncated download runs nothing.
main() {

ROLE_NAME="LaunchpadDeploymentRole"
POLICY_NAME="LaunchpadDeploymentPolicy"

_abort_aws() {
  echo "" >&2
  echo "ERROR: AWS rejected the step '$1':" >&2
  printf '%s\n' "$2" | sed 's/^/  /' >&2
  case "$2" in
    *AccessDenied*|*UnauthorizedOperation*|*"not authorized"*|*"explicit deny"*)
      echo "" >&2
      echo "Your AWS identity is missing a permission for this step, or an organization SCP," >&2
      echo "a permissions boundary, or a session that requires MFA is blocking it." >&2
      echo "Needed: sts:GetCallerIdentity iam:GetRole iam:DetachRolePolicy iam:DeleteRole" >&2
      echo "        iam:GetPolicy iam:ListPolicyVersions iam:DeletePolicyVersion iam:DeletePolicy" >&2
      ;;
    *DeleteConflict*)
      echo "" >&2
      echo "Something else still depends on this entity (another policy attached to the role," >&2
      echo "or the policy attached to another role). Detach it, then re-run this script." >&2
      ;;
  esac
  echo "Re-running after fixing the cause is safe: finished steps are skipped." >&2
  exit 1
}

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

# Runs one delete-style call; NoSuchEntity means it is already gone, which is the goal.
_remove() {
  local what="$1" out
  shift
  if out=$("$@" 2>&1); then
    echo "Done: ${what}"
    return 0
  fi
  case "$out" in
    *NoSuchEntity*) echo "Already gone: ${what}" ;;
    *) _abort_aws "$what" "$out" ;;
  esac
}

if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: the AWS CLI ('aws') was not found." >&2
  echo "       Easiest fix: run this in AWS CloudShell (the terminal icon in the AWS console's" >&2
  echo "       top bar). On your own machine, install AWS CLI v2:" >&2
  echo "       https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html" >&2
  exit 1
fi

if ! ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>&1); then
  echo "ERROR: could not read your AWS identity ('aws sts get-caller-identity' failed):" >&2
  printf '%s\n' "$ACCOUNT_ID" | sed 's/^/  /' >&2
  echo "You are probably not logged in, or your session expired. On your own machine run" >&2
  echo "'aws sso login' or 'aws configure', then re-run this command. CloudShell is always logged in." >&2
  exit 1
fi

echo "=========================================="
echo "Launchpad AWS Role Removal"
echo "AWS account: ${ACCOUNT_ID}"
echo "=========================================="

if [ -n "${LAUNCHPAD_EXPECTED_ACCOUNT_ID:-}" ] && [ "$LAUNCHPAD_EXPECTED_ACCOUNT_ID" != "$ACCOUNT_ID" ]; then
  echo "ERROR: you are signed in to AWS account ${ACCOUNT_ID} but this infrastructure was" >&2
  echo "       created for account ${LAUNCHPAD_EXPECTED_ACCOUNT_ID}. Switch accounts and re-run. Nothing was changed." >&2
  exit 1
fi

POLICY_ARN="arn:aws:iam::${ACCOUNT_ID}:policy/${POLICY_NAME}"
ROLE_PRESENT=0
POLICY_PRESENT=0

if _iam_exists "iam:GetRole" aws iam get-role --role-name "${ROLE_NAME}"; then
  ROLE_PRESENT=1
  MANAGED_BY=$(aws iam get-role --role-name "${ROLE_NAME}" \
    --query "Role.Tags[?Key=='launchpad:managed-by'].Value | [0]" --output text)
  if [ "$MANAGED_BY" = "cloudformation" ]; then
    echo "ERROR: ${ROLE_NAME} is managed by a CloudFormation stack (tag launchpad:managed-by=cloudformation)." >&2
    echo "       Deleting it here would leave the stack drifted. Delete the stack instead:" >&2
    echo "       aws cloudformation delete-stack --stack-name <your-stack-name>" >&2
    echo "       Nothing was changed." >&2
    exit 1
  fi
  SERVED_TYPES=$(aws iam get-role --role-name "${ROLE_NAME}" \
    --query "Role.Tags[?Key=='launchpad:compute-types'].Value | [0]" --output text)
  if { [ -z "$SERVED_TYPES" ] || [ "$SERVED_TYPES" = "None" ]; } && [ "${LAUNCHPAD_DELETE_UNTAGGED:-0}" != "1" ]; then
    echo "ERROR: ${ROLE_NAME} has no Launchpad tag (launchpad:compute-types), so this script cannot" >&2
    echo "       tell that Launchpad created it. If it came from an older Launchpad script and you are" >&2
    echo "       sure, re-run with LAUNCHPAD_DELETE_UNTAGGED=1. Nothing was changed." >&2
    exit 1
  fi
fi

if _iam_exists "iam:GetPolicy" aws iam get-policy --policy-arn "${POLICY_ARN}"; then
  POLICY_PRESENT=1
fi

# Keyless trust: the OIDC providers the role trusts (read before the role is deleted), plus the one
# for LAUNCHPAD_OIDC_ISSUER when given. Each is only a candidate; see _remove_oidc_provider.
OIDC_PROVIDERS=""
if [ "$ROLE_PRESENT" = "1" ]; then
  OIDC_PROVIDERS=$(aws iam get-role --role-name "${ROLE_NAME}" \
    --query "Role.AssumeRolePolicyDocument.Statement[?Action=='sts:AssumeRoleWithWebIdentity'].Principal.Federated" \
    --output text)
  [ "$OIDC_PROVIDERS" = "None" ] && OIDC_PROVIDERS=""
fi
if [ -n "${LAUNCHPAD_OIDC_ISSUER:-}" ]; then
  case "$LAUNCHPAD_OIDC_ISSUER" in
    https://*) OIDC_PROVIDERS="$OIDC_PROVIDERS arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${LAUNCHPAD_OIDC_ISSUER#https://}" ;;
    *) echo "ERROR: LAUNCHPAD_OIDC_ISSUER must be an https:// origin. Nothing was changed." >&2; exit 1 ;;
  esac
fi
_present=""
for _arn in $OIDC_PROVIDERS; do
  case " $_present " in *" $_arn "*) continue ;; esac
  case "$_arn" in arn:aws:iam::"${ACCOUNT_ID}":oidc-provider/*) ;; *) continue ;; esac
  if _iam_exists "iam:GetOpenIDConnectProvider" aws iam get-open-id-connect-provider \
      --open-id-connect-provider-arn "$_arn"; then
    _present="$_present $_arn"
  fi
done
OIDC_PROVIDERS="${_present# }"
unset _present _arn

if [ "$ROLE_PRESENT" = "0" ] && [ "$POLICY_PRESENT" = "0" ] && [ -z "$OIDC_PROVIDERS" ]; then
  echo "Nothing to remove: ${ROLE_NAME} and ${POLICY_NAME} do not exist in account ${ACCOUNT_ID}."
  exit 0
fi

echo "This will remove from account ${ACCOUNT_ID}:"
[ "$ROLE_PRESENT" = "1" ] && echo "  - IAM role   ${ROLE_NAME}"
[ "$POLICY_PRESENT" = "1" ] && echo "  - IAM policy ${POLICY_NAME} (all versions)"
for _arn in $OIDC_PROVIDERS; do
  echo "  - IAM OIDC provider ${_arn} (only if this Launchpad script created it and no other role trusts it)"
done
echo "Launchpad will no longer be able to manage this account."

if [ "${LAUNCHPAD_ASSUME_YES:-0}" != "1" ]; then
  printf 'Type the AWS account id (%s) to confirm: ' "$ACCOUNT_ID"
  if ! { read -r ANSWER </dev/tty; } 2>/dev/null; then
    echo "" >&2
    echo "ERROR: no terminal to confirm on. Re-run with LAUNCHPAD_ASSUME_YES=1 to skip the prompt." >&2
    exit 1
  fi
  if [ "$ANSWER" != "$ACCOUNT_ID" ]; then
    echo "Account id did not match. Nothing was changed." >&2
    exit 1
  fi
fi

# IAM refuses delete-role while a policy is attached, and delete-policy while it is
# attached anywhere or has non-default versions, so the order below is not optional.
if [ "$ROLE_PRESENT" = "1" ]; then
  _remove "detached ${POLICY_NAME} from ${ROLE_NAME}" \
    aws iam detach-role-policy --role-name "${ROLE_NAME}" --policy-arn "${POLICY_ARN}"
  _remove "deleted role ${ROLE_NAME}" aws iam delete-role --role-name "${ROLE_NAME}"
fi

if [ "$POLICY_PRESENT" = "1" ]; then
  OLD_VERSIONS=$(aws iam list-policy-versions --policy-arn "${POLICY_ARN}" \
    --query 'Versions[?IsDefaultVersion==`false`].VersionId' --output text)
  for OLD_VERSION in $OLD_VERSIONS; do
    _remove "deleted policy version ${OLD_VERSION}" \
      aws iam delete-policy-version --policy-arn "${POLICY_ARN}" --version-id "${OLD_VERSION}"
  done
  _remove "deleted policy ${POLICY_NAME}" aws iam delete-policy --policy-arn "${POLICY_ARN}"
fi

# Deleted only when create_aws_role.sh created it and no remaining role names it in its trust, so
# a provider the customer created or still uses elsewhere is never touched.
_remove_oidc_provider() {
  local arn="$1" tag users
  tag=$(aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$arn" \
    --query "Tags[?Key=='launchpad:managed-by'].Value | [0]" --output text)
  if [ "$tag" != "create_aws_role.sh" ]; then
    echo "Kept: IAM OIDC provider ${arn} (not created by Launchpad's script)"
    return 0
  fi
  users=$(aws iam list-roles --query "Roles[?contains(to_string(AssumeRolePolicyDocument), '${arn}')].RoleName" --output text)
  if [ -n "$users" ] && [ "$users" != "None" ]; then
    echo "Kept: IAM OIDC provider ${arn} (still trusted by: ${users})"
    return 0
  fi
  _remove "deleted IAM OIDC provider ${arn}" \
    aws iam delete-open-id-connect-provider --open-id-connect-provider-arn "$arn"
}
for _arn in $OIDC_PROVIDERS; do
  _remove_oidc_provider "$_arn"
done

echo ""
echo "=========================================="
echo "Launchpad access removed from account ${ACCOUNT_ID}"
echo "=========================================="
echo "Resources Launchpad already created (VPC, ECS/EKS, load balancer, ...) were not touched."

}

main "$@"
