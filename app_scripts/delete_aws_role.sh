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

If another Launchpad install or infrastructure still trusts the role (a second infra:<id> subject,
another issuer, an ExternalId that is not this infrastructure's, or a statement that names none),
nothing shared is deleted: the role, the policy, the OIDC provider and the Terraform state stay, and
only this infrastructure's own trust statement is removed (needs LAUNCHPAD_INFRA_ID). If the trust
policy cannot be read, it counts as shared.

Safe to run repeatedly: anything already gone is skipped. It only touches the two
fixed Launchpad names, and it refuses a role that is managed by a CloudFormation stack
(delete the stack instead) or that carries no Launchpad tag (created by an older script).

This does NOT delete resources Launchpad created in the account (VPC, ECS/EKS, load
balancer, ...). Destroy the infrastructure from the Launchpad dashboard first ("Delete
everything"); once the role is gone Launchpad can no longer clean those up for you.

Remove Launchpad completely (LAUNCHPAD_REMOVE_ALL=1): also deletes the Terraform state
buckets (launchpad-tf-state-<account>-<region>, every object version) and lock tables
(launchpad-tf-locks-<account>-<region>). It first checks every region that has a state bucket,
plus us-east-1, for resources still tagged ManagedBy=launchpad, and refuses while any remain,
because without the role Launchpad can no longer remove them. Afterwards run verify_cleanup.sh.

Environment variables (all optional):
  LAUNCHPAD_EXPECTED_ACCOUNT_ID    Abort unless you are signed in to this AWS account.
  LAUNCHPAD_INFRA_ID               This infrastructure's id (the dashboard sets it). Tells the script which
                                   trust statement is yours when the role is shared. Without it a role
                                   that names more than one infrastructure is left untouched.
  LAUNCHPAD_ASSUME_YES             Set to "1" to skip the typed account-id confirmation.
  LAUNCHPAD_DELETE_UNTAGGED        Set to "1" to also remove a role that has no Launchpad tag.
  LAUNCHPAD_OIDC_ISSUER            Launchpad's issuer (https origin), to find its OIDC provider when
                                   the role is already gone.
  LAUNCHPAD_REMOVE_ALL             Set to "1" to also delete Terraform state and lock tables (see above).
  LAUNCHPAD_REGIONS                Extra regions to check and clean with LAUNCHPAD_REMOVE_ALL (comma list).
  LAUNCHPAD_FORCE                  Set to "1" to remove everything even though Launchpad-tagged
                                   resources were found (they stay, and keep costing money).
  LAUNCHPAD_REMOVE_OIDC_PROVIDER   "1" deletes the OIDC provider without asking, "0" keeps it. Unset:
                                   asked at the terminal (deleted with LAUNCHPAD_ASSUME_YES=1).
  LAUNCHPAD_OTHER_INFRAS           Set by the dashboard: how many other Launchpad infrastructures use
                                   this account. They stop working once the role is gone.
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

# Whether the role is also trusted by something else. Anything unreadable counts as shared: the safe
# answer to "is another install using this?" is yes. python3 reads the trust policy because the AWS
# CLI's own queries cannot say which statements belong to which infrastructure.
SHARED_REASONS=""
TRUST_PY=$(cat <<'PYEOF'
import json, os, sys

doc = json.loads(os.environ["TRUST_DOC"])
mine_id = os.environ.get("MINE_ID", "")
issuer = os.environ.get("ISSUER_HOST", "")
mine = {mine_id, "infra:" + mine_id} if mine_id else set()


def as_list(value):
    return value if isinstance(value, list) else [] if value is None else [value]


def statements():
    found = doc.get("Statement", [])
    return [found] if isinstance(found, dict) else found


def identifier_keys(statement):
    equals = (statement.get("Condition") or {}).get("StringEquals") or {}
    return [k for k in equals if k == "sts:ExternalId" or k.endswith(":sub")]


def provider_host(statement):
    federated = as_list((statement.get("Principal") or {}).get("Federated"))
    return federated[0].split("oidc-provider/")[-1] if federated else None


def classify():
    identities, hosts, unattributed = set(), set(), 0
    for statement in statements():
        if statement.get("Effect") != "Allow":
            continue
        keys = identifier_keys(statement)
        if not keys:
            unattributed += 1
            continue
        host = provider_host(statement)
        if host:
            hosts.add(host)
        equals = statement["Condition"]["StringEquals"]
        identities |= {str(v) for k in keys for v in as_list(equals[k])}
    others = identities - mine if mine_id else (identities if len(identities) > 1 else set())
    foreign_hosts = hosts - {issuer} if issuer else (hosts if len(hosts) > 1 else set())
    if others:
        print("the trust policy names %d other infrastructure(s)" % len(others))
    if foreign_hosts:
        print("the trust policy names another issuer (%s)" % ", ".join(sorted(foreign_hosts)))
    if unattributed:
        print("the trust policy has a statement that is not tied to one infrastructure")


def strip():
    kept, changed = [], False
    for statement in statements():
        keys = identifier_keys(statement) if statement.get("Effect") == "Allow" else []
        if not keys:
            kept.append(statement)
            continue
        equals = statement["Condition"]["StringEquals"]
        left = {k: [v for v in as_list(equals[k]) if str(v) not in mine] for k in keys}
        if any(len(left[k]) != len(as_list(equals[k])) for k in keys):
            changed = True
        if all(left[k] for k in keys):
            equals.update({k: v[0] if len(v) == 1 else v for k, v in left.items()})
            kept.append(statement)
    if changed and any(s.get("Effect") == "Allow" for s in kept):
        doc["Statement"] = kept
        print(json.dumps(doc))


{"classify": classify, "strip": strip}[sys.argv[1]]()
PYEOF
)

_trust_py() {
  TRUST_DOC="$TRUST_DOC" MINE_ID="${LAUNCHPAD_INFRA_ID:-}" ISSUER_HOST="${LAUNCHPAD_OIDC_ISSUER#https://}" \
    python3 -I -c "$TRUST_PY" "$1"
}

if [ "$ROLE_PRESENT" = "1" ]; then
  TRUST_DOC=""
  if ! command -v python3 >/dev/null 2>&1; then
    SHARED_REASONS="python3 is not installed, so the role's trust policy cannot be read (CloudShell has it)"
  elif ! TRUST_DOC=$(aws iam get-role --role-name "${ROLE_NAME}" --query Role.AssumeRolePolicyDocument --output json 2>/dev/null) \
      || ! SHARED_REASONS=$(_trust_py classify 2>/dev/null); then
    SHARED_REASONS="the role's trust policy could not be read"
  fi
fi

# Remove-all: the Terraform state backend, one bucket and one lock table per region Launchpad used.
STATE_BUCKETS=""
LOCK_TABLES=""
if [ "${LAUNCHPAD_REMOVE_ALL:-0}" = "1" ] && [ -z "$SHARED_REASONS" ]; then
  if ! STATE_BUCKETS=$(aws s3api list-buckets \
      --query "Buckets[?starts_with(Name, 'launchpad-tf-state-${ACCOUNT_ID}-')].Name" --output text 2>&1); then
    _abort_aws "s3:ListAllMyBuckets" "$STATE_BUCKETS"
  fi
  [ "$STATE_BUCKETS" = "None" ] && STATE_BUCKETS=""
  SCAN_REGIONS="us-east-1 $(printf '%s' "${LAUNCHPAD_REGIONS:-}" | tr ',' ' ')"
  for _bucket in $STATE_BUCKETS; do
    SCAN_REGIONS="$SCAN_REGIONS ${_bucket#"launchpad-tf-state-${ACCOUNT_ID}-"}"
  done
  # shellcheck disable=SC2086  # split the space-separated list on purpose
  SCAN_REGIONS=$(printf '%s\n' $SCAN_REGIONS | sort -u | tr '\n' ' ')

  STILL_THERE=""
  for _region in $SCAN_REGIONS; do
    if ! _found=$(aws resourcegroupstaggingapi get-resources --region "$_region" \
        --tag-filters Key=ManagedBy,Values=launchpad --query 'ResourceTagMappingList[].ResourceARN' \
        --output text 2>&1); then
      _abort_aws "tag:GetResources in ${_region}" "$_found"
    fi
    [ "$_found" = "None" ] || STILL_THERE="$STILL_THERE $_found"
    _table="launchpad-tf-locks-${ACCOUNT_ID}-${_region}"
    if _out=$(aws dynamodb describe-table --region "$_region" --table-name "$_table" \
        --query 'Table.TableName' --output text 2>&1); then
      LOCK_TABLES="$LOCK_TABLES ${_region}:${_table}"
    else
      case "$_out" in
        *ResourceNotFoundException*) ;;
        *) _abort_aws "dynamodb:DescribeTable ${_table}" "$_out" ;;
      esac
    fi
  done
  LOCK_TABLES="${LOCK_TABLES# }"
  STILL_THERE="${STILL_THERE# }"
  if [ -n "$STILL_THERE" ]; then
    echo "" >&2
    echo "Launchpad-created resources still exist in this account (tagged ManagedBy=launchpad):" >&2
    for _arn in $STILL_THERE; do echo "  - ${_arn}" >&2; done
    if [ "${LAUNCHPAD_FORCE:-0}" != "1" ]; then
      echo "" >&2
      echo "ERROR: Launchpad needs ${ROLE_NAME} to delete these. Use \"Delete everything\" on each" >&2
      echo "       infrastructure in the dashboard first, then re-run this script. Nothing was changed." >&2
      echo "       verify_cleanup.sh prints a removal command for each one. AWS can keep listing a" >&2
      echo "       resource for a while after it is deleted; if verify_cleanup.sh reports nothing" >&2
      echo "       billable, re-run with LAUNCHPAD_FORCE=1." >&2
      exit 1
    fi
    echo "LAUNCHPAD_FORCE=1: continuing. The resources above are NOT removed by this script." >&2
  fi
fi

if [ "$ROLE_PRESENT" = "0" ] && [ "$POLICY_PRESENT" = "0" ] && [ -z "$OIDC_PROVIDERS" ] \
    && [ -z "$STATE_BUCKETS" ] && [ -z "$LOCK_TABLES" ]; then
  echo "Nothing to remove: ${ROLE_NAME} and ${POLICY_NAME} do not exist in account ${ACCOUNT_ID}."
  exit 0
fi

if [ -n "$SHARED_REASONS" ]; then
  echo "${ROLE_NAME} in account ${ACCOUNT_ID} is shared, so it is NOT being deleted:"
  printf '%s\n' "$SHARED_REASONS" | sed 's/^/  - /'
  echo "The role, ${POLICY_NAME}, the IAM OIDC provider and the Terraform state stay."
  if [ -n "${LAUNCHPAD_INFRA_ID:-}" ]; then
    echo "Only this infrastructure's own trust statement (${LAUNCHPAD_INFRA_ID}) is removed from the role."
  else
    echo "Nothing is changed: set LAUNCHPAD_INFRA_ID to this infrastructure's id to remove only its trust statement."
  fi
else
echo "This will remove from account ${ACCOUNT_ID}:"
[ "$ROLE_PRESENT" = "1" ] && echo "  - IAM role   ${ROLE_NAME}"
[ "$POLICY_PRESENT" = "1" ] && echo "  - IAM policy ${POLICY_NAME} (all versions)"
for _arn in $OIDC_PROVIDERS; do
  echo "  - IAM OIDC provider ${_arn} (only if this Launchpad script created it and no other role trusts it)"
done
for _bucket in $STATE_BUCKETS; do
  echo "  - S3 bucket ${_bucket} (Terraform state, every object version)"
done
for _entry in $LOCK_TABLES; do
  echo "  - DynamoDB table ${_entry#*:} (Terraform locks, ${_entry%%:*})"
done
echo "Launchpad will no longer be able to manage this account."
if [ "${LAUNCHPAD_OTHER_INFRAS:-0}" != "0" ]; then
  echo "WARNING: ${LAUNCHPAD_OTHER_INFRAS} other Launchpad infrastructure(s) use this account. They stop working,"
  echo "         and Launchpad can no longer delete what they created. Delete them first if you are leaving."
fi
fi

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

_remove_own_trust_statement() {
  local policy_file new_doc
  if [ -z "${LAUNCHPAD_INFRA_ID:-}" ]; then
    echo "Kept: everything. Re-run with LAUNCHPAD_INFRA_ID=<this infrastructure's id> to remove only its trust statement."
    return 0
  fi
  if ! new_doc=$(_trust_py strip 2>/dev/null); then
    echo "Kept: everything. This infrastructure's trust statement could not be worked out from the policy."
    return 0
  fi
  if [ -z "$new_doc" ]; then
    echo "Already gone: no trust statement for ${LAUNCHPAD_INFRA_ID} on ${ROLE_NAME}"
    return 0
  fi
  policy_file=$(mktemp)
  printf '%s' "$new_doc" > "$policy_file"
  _remove "removed ${LAUNCHPAD_INFRA_ID} from the trust policy of ${ROLE_NAME}" \
    aws iam update-assume-role-policy --role-name "${ROLE_NAME}" --policy-document "file://${policy_file}"
  rm -f "$policy_file"
}

if [ -n "$SHARED_REASONS" ]; then
  _remove_own_trust_statement
  echo ""
  echo "Kept: IAM role ${ROLE_NAME}, IAM policy ${POLICY_NAME}, the IAM OIDC provider and the Terraform state"
  echo "(another Launchpad install or infrastructure still uses them)."
  exit 0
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
# Asked separately: the provider is free, and a customer may want to keep it for another
# integration with the same issuer. _remove_oidc_provider still refuses one we did not create.
_want_oidc_removal() {
  case "${LAUNCHPAD_REMOVE_OIDC_PROVIDER:-}" in
    1) return 0 ;;
    0) return 1 ;;
  esac
  [ "${LAUNCHPAD_ASSUME_YES:-0}" = "1" ] && return 0
  printf 'Also delete the IAM OIDC provider %s? It is free; keep it if something else uses it. [y/N] ' "$1"
  local answer=""
  { read -r answer </dev/tty; } 2>/dev/null || answer=""
  case "$answer" in y|Y|yes|YES) return 0 ;; esac
  return 1
}
for _arn in $OIDC_PROVIDERS; do
  if _want_oidc_removal "$_arn"; then
    _remove_oidc_provider "$_arn"
  else
    echo "Kept: IAM OIDC provider ${_arn} (you chose to keep it)"
  fi
done

# Empties a versioned bucket 1000 versions at a time (delete-objects' limit), then deletes it.
_empty_and_delete_bucket() {
  local bucket="$1" batch out file
  file=$(mktemp)
  while :; do
    if ! batch=$(aws s3api list-object-versions --bucket "$bucket" --max-items 1000 \
        --query '{Objects: [Versions, DeleteMarkers][][].{Key: Key, VersionId: VersionId}, Quiet: `true`}' \
        --output json 2>&1); then
      case "$batch" in *NoSuchBucket*) echo "Already gone: S3 bucket ${bucket}"; rm -f "$file"; return 0 ;; esac
      rm -f "$file"
      _abort_aws "s3:ListBucketVersions ${bucket}" "$batch"
    fi
    case "$batch" in *'"Key"'*) ;; *) break ;; esac
    printf '%s' "$batch" > "$file"
    if ! out=$(aws s3api delete-objects --bucket "$bucket" --delete "file://${file}" 2>&1); then
      rm -f "$file"
      _abort_aws "s3:DeleteObjectVersion ${bucket}" "$out"
    fi
  done
  rm -f "$file"
  if out=$(aws s3api delete-bucket --bucket "$bucket" 2>&1); then
    echo "Done: deleted S3 bucket ${bucket}"
  else
    case "$out" in
      *NoSuchBucket*) echo "Already gone: S3 bucket ${bucket}" ;;
      *) _abort_aws "s3:DeleteBucket ${bucket}" "$out" ;;
    esac
  fi
}
for _bucket in $STATE_BUCKETS; do
  _empty_and_delete_bucket "$_bucket"
done
for _entry in $LOCK_TABLES; do
  if _out=$(aws dynamodb delete-table --region "${_entry%%:*}" --table-name "${_entry#*:}" 2>&1); then
    echo "Done: deleted DynamoDB table ${_entry#*:}"
  else
    case "$_out" in
      *ResourceNotFoundException*) echo "Already gone: DynamoDB table ${_entry#*:}" ;;
      *) _abort_aws "dynamodb:DeleteTable ${_entry#*:}" "$_out" ;;
    esac
  fi
done

echo ""
echo "=========================================="
echo "Launchpad access removed from account ${ACCOUNT_ID}"
echo "=========================================="
if [ "${LAUNCHPAD_REMOVE_ALL:-0}" = "1" ]; then
  echo "Check that nothing is left (read-only): bash verify_cleanup.sh"
else
  echo "Resources Launchpad already created (VPC, ECS/EKS, load balancer, ...) were not touched."
  echo "To also remove Launchpad's Terraform state: re-run with LAUNCHPAD_REMOVE_ALL=1."
fi

}

main "$@"
