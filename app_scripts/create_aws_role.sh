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
  LAUNCHPAD_REGION                 The infrastructure's deployment region. The read-only account preflight
                                   checks it (SCP/region access, quotas, leftovers) before any change;
                                   unset skips the preflight. The dashboard's generated command sets it.
  LAUNCHPAD_SKIP_PREFLIGHT         Set to "1" to skip the account preflight.
  LAUNCHPAD_PREFLIGHT_ONLY         Set to "1" to run only the preflight and stop before any change.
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

_is_expired_credentials() {
  case "$1" in
    *ExpiredToken*|*"token included in the request is expired"*|*"Token has expired"*|*"SSO session"*"expired"*|*"Error when retrieving token from sso"*) return 0 ;;
  esac
  return 1
}

_print_expired_credentials_help() {
  echo "" >&2
  echo "Your AWS login has expired. Nothing was changed in your account." >&2
  echo "Sign in again, then re-run the same command:" >&2
  echo "  aws sso login${AWS_PROFILE:+ --profile $AWS_PROFILE}     (SSO), or refresh your access keys / session token" >&2
  echo "  aws sts get-caller-identity${AWS_PROFILE:+ --profile $AWS_PROFILE}     (should print your account)" >&2
}

# An organization SCP, a permissions boundary, or an MFA-required session can each
# deny these calls even when the identity's own policy allows them.
_abort_aws() {
  echo "" >&2
  echo "ERROR: AWS rejected the step '$1':" >&2
  printf '%s\n' "$2" | sed 's/^/  /' >&2
  if _is_expired_credentials "$2"; then
    _print_expired_credentials_help
    exit 1
  fi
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

# Prints its only argument when it is exactly one IAM user ARN; prints nothing otherwise.
_single_iam_user() {
  [ "$#" = 1 ] || return 0
  case "$1" in
    arn:aws:iam::[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]:user/*)
      case "${1#*:user/}" in ""|*/*) ;; *) printf '%s' "$1" ;; esac ;;
  esac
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

########################################
# ACCOUNT PREFLIGHT (read-only)
########################################
# Checks the deployment region and account before anything is created, so problems
# that would otherwise fail provisioning 10 minutes later (an SCP denying the region,
# a quota at zero, leftovers from an earlier run) show up here with a fix. Every call
# is a read. Only a FAIL stops the script, before any change; WARN and SKIP never do.
# LAUNCHPAD_SKIP_PREFLIGHT=1 skips it, LAUNCHPAD_PREFLIGHT_ONLY=1 runs it and stops.
# Bump PREFLIGHT_VERSION when the set of checks changes.
PREFLIGHT_VERSION=2
PF_FAILS=0
PF_WARNS=0
PF_ERR=""

_pf() {
  local level="$1"
  shift
  # A refresh run on a working infrastructure only reports: its own VPC, IPs and load
  # balancer already count against the quotas, and a FAIL must not block the refresh.
  [ "$level" = FAIL ] && [ "$PF_STRICT" != 1 ] && level=WARN
  case "$level" in
    FAIL) PF_FAILS=$((PF_FAILS + 1)) ;;
    WARN) PF_WARNS=$((PF_WARNS + 1)) ;;
  esac
  printf '  [%s] %s\n' "$level" "$1"
  shift
  while [ $# -gt 0 ]; do
    printf '         %s\n' "$1"
    shift
  done
}

# scp | optin | denied | other, from the stderr of the last failed probe.
_pf_kind() {
  case "$1" in
    *"service control policy"*) echo scp ;;
    *OptInRequired*|*"not enabled"*|*"not subscribed"*|*UnrecognizedClient*|*"security token included in the request is invalid"*) echo optin ;;
    *AccessDenied*|*UnauthorizedOperation*|*"not authorized"*|*"explicit deny"*) echo denied ;;
    *) echo other ;;
  esac
}

# Runs an AWS CLI read; the output lands in PF_OUT, stderr in PF_ERR.
_pf_aws() {
  PF_ERR=""
  if PF_OUT=$(aws "$@" 2>"$WORK_DIR/pf.err"); then
    return 0
  fi
  PF_ERR=$(head -c 400 "$WORK_DIR/pf.err")
  if _is_expired_credentials "$PF_ERR"; then
    _abort_aws "the account preflight" "$PF_ERR"
  fi
  return 1
}

_pf_region_reachable() {
  aws ec2 describe-availability-zones --region "$1" --query 'length(AvailabilityZones)' \
    --output text >/dev/null 2>&1
}

# Every opted-in region this identity may use, for the "pick another region" fix.
_pf_allowed_regions() {
  local listed="" r allowed=""
  for r in us-east-1 us-west-2 eu-west-1 ap-south-1 eu-central-1; do
    if listed=$(aws ec2 describe-regions --region "$r" --query 'Regions[].RegionName' --output text 2>/dev/null); then
      break
    fi
  done
  [ -n "$listed" ] || listed="us-east-1 us-east-2 us-west-1 us-west-2 eu-west-1 eu-west-2 eu-central-1 ap-south-1 ap-southeast-1 ap-southeast-2 ap-northeast-1 ca-central-1 sa-east-1"
  for r in $listed; do
    if _pf_region_reachable "$r"; then allowed="${allowed} ${r}"; fi
  done
  echo "${allowed# }"
}

# One service in the deployment region. An SCP denial is a FAIL when Launchpad needs the
# service ($1 = need) and a WARN when only an optional feature does ($1 = optional).
_pf_service() {
  local need="$1" label="$2"
  shift 2
  if _pf_aws "$@"; then
    _pf PASS "$label"
    return
  fi
  case "$(_pf_kind "$PF_ERR")" in
    scp)
      if [ "$need" = need ]; then
        _pf FAIL "$label: denied by an organization SCP" \
          "Launchpad needs this service. Ask your AWS organization admin to allow it in ${PF_REGION}."
      else
        _pf WARN "$label: denied by an organization SCP" "$PF_OPTIONAL_NOTE"
      fi ;;
    denied) _pf SKIP "$label: your identity may not read it (Launchpad's role gets its own permissions)" ;;
    *) _pf WARN "$label: could not check ($(printf '%s' "$PF_ERR" | tr '\n' ' ' | cut -c1-160))" ;;
  esac
}

# Applied quota value, falling back to the AWS default when no applied value exists.
_pf_quota() {
  local service="$1" code="$2" value
  value=$(aws service-quotas get-service-quota --region "$PF_REGION" --service-code "$service" --quota-code "$code" \
    --query 'Quota.Value' --output text 2>/dev/null) ||
  value=$(aws service-quotas get-aws-default-service-quota --region "$PF_REGION" --service-code "$service" --quota-code "$code" \
    --query 'Quota.Value' --output text 2>/dev/null) || value=""
  case "$value" in ""|None) echo "" ;; *) echo "${value%%.*}" ;; esac
}

# quota check: label, service, code, in-use count ("" = unknown), how many Launchpad adds.
_pf_quota_check() {
  local label="$1" service="$2" code="$3" used="$4" adds="$5" limit
  limit=$(_pf_quota "$service" "$code")
  if [ -z "$limit" ]; then
    _pf SKIP "$label quota: not readable (Service Quotas); check it in the console if provisioning fails"
    return
  fi
  if [ -n "$used" ] && [ $((used + adds)) -gt "$limit" ]; then
    _pf FAIL "$label: ${used} of ${limit} in use, Launchpad needs ${adds} more" \
      "Delete unused ones in ${PF_REGION}, or request an increase: Service Quotas > ${service} > ${code}."
  elif [ -z "$used" ] && [ "$limit" -lt "$adds" ]; then
    _pf FAIL "$label: quota is ${limit}, Launchpad needs at least ${adds}" \
      "Request an increase: Service Quotas > ${service} > ${code} in ${PF_REGION}."
  else
    _pf PASS "$label: ${used:-?} of ${limit} in use"
  fi
}

_pf_count() {
  if _pf_aws "$@"; then
    case "$PF_OUT" in ''|None) echo 0 ;; *) echo "$PF_OUT" ;; esac
  else
    echo ""
  fi
}

_preflight_aws() {
  PF_REGION="$LAUNCHPAD_REGION"
  # First onboarding (or a manual run): everything is checked and a FAIL stops the script.
  PF_STRICT=0
  { [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ] || [ "$CALLBACK_CONFIGURED" != 1 ]; } && PF_STRICT=1
  PF_OPTIONAL_NOTE="Only an optional feature needs it; provisioning still works."
  echo ""
  echo "Account preflight v${PREFLIGHT_VERSION}, region ${PF_REGION} (read-only; a read your identity may not make is skipped)"

  # 1. The region itself. An SCP that denies the region denies everything Launchpad does
  #    there, for this identity and for LaunchpadDeploymentRole alike.
  if _pf_aws ec2 describe-availability-zones --region "$PF_REGION" \
      --query "length(AvailabilityZones[?State=='available'])" --output text; then
    if [ "${PF_OUT:-0}" -lt 2 ]; then
      _pf FAIL "Region ${PF_REGION}: ${PF_OUT} availability zone(s) available; Launchpad's network needs 2"
    else
      _pf PASS "Region ${PF_REGION} is usable (${PF_OUT} availability zones)"
    fi
  else
    case "$(_pf_kind "$PF_ERR")" in
      scp|optin)
        local why allowed
        if [ "$(_pf_kind "$PF_ERR")" = scp ]; then
          why="denied by a service control policy (SCP) from your AWS organization"
        else
          why="not enabled for this account"
        fi
        echo "         checking which regions you can use..."
        allowed=$(_pf_allowed_regions)
        if [ -n "$allowed" ]; then
          _pf FAIL "Region ${PF_REGION} is ${why}." \
            "Regions that work for this account: ${allowed}" \
            "Fix: in the Launchpad dashboard, create a new infrastructure in one of those regions" \
            "(the region cannot be changed later), then run the command it gives you." \
            "Or ask your AWS organization admin to allow ${PF_REGION}."
        else
          _pf FAIL "Region ${PF_REGION} is ${why}, and no other region answered either." \
            "Ask your AWS organization admin which regions this account may use."
        fi
        PF_REGION_DEAD=1 ;;
      denied) _pf SKIP "Region ${PF_REGION}: your identity may not call ec2:DescribeAvailabilityZones" ;;
      *) _pf WARN "Region ${PF_REGION}: could not check ($(printf '%s' "$PF_ERR" | tr '\n' ' ' | cut -c1-160))" ;;
    esac
  fi

  if [ "${PF_REGION_DEAD:-0}" != 1 ]; then
    # 2. Each service Launchpad provisions, one cheap read each. SCPs are often written per
    #    service ("deny everything except ...") rather than per region.
    _pf_service need "VPC and networking (EC2)" ec2 describe-vpcs --region "$PF_REGION" --max-items 1
    _pf_service need "ECS" ecs list-clusters --region "$PF_REGION" --max-items 1
    _pf_service need "Load balancers (ELB)" elbv2 describe-load-balancers --region "$PF_REGION" --max-items 1
    _pf_service need "Container registry (ECR)" ecr describe-repositories --region "$PF_REGION" --max-items 1
    _pf_service need "Image builds (CodeBuild)" codebuild list-projects --region "$PF_REGION"
    _pf_service need "Logs (CloudWatch Logs)" logs describe-log-groups --region "$PF_REGION" --limit 1
    _pf_service need "Terraform lock table (DynamoDB)" dynamodb list-tables --region "$PF_REGION" --max-items 1
    [ "$COMPUTE_TYPE" = "eks" ] && _pf_service need "EKS" eks list-clusters --region "$PF_REGION" --max-items 1
    # CloudFront's API and the certificates it serves live in us-east-1, whatever the
    # deployment region: a region-deny SCP that exempts global services can still deny these.
    _pf_service need "App URL (CloudFront)" cloudfront list-distributions --max-items 1
    PF_OPTIONAL_NOTE="Only custom domains need ACM in us-east-1; the default CloudFront URL still works."
    _pf_service optional "Custom-domain certificates (ACM in us-east-1)" acm list-certificates --region us-east-1 --max-items 1
    PF_OPTIONAL_NOTE="Only managed databases need it; apps without a database are unaffected."
    _pf_service optional "Database credentials (Secrets Manager)" secretsmanager list-secrets --region "$PF_REGION" --max-results 1
    _pf_service optional "Database encryption keys (KMS)" kms list-keys --region "$PF_REGION" --limit 1

    if [ "$PF_STRICT" = 1 ]; then
    # 3. Quotas Launchpad's network, cluster and builds consume. Only a sure shortfall
    #    fails; an unreadable quota is skipped.
    local vpcs eips igws albs dists builds
    vpcs=$(_pf_count ec2 describe-vpcs --region "$PF_REGION" --query 'length(Vpcs)' --output text)
    eips=$(_pf_count ec2 describe-addresses --region "$PF_REGION" --query 'length(Addresses)' --output text)
    igws=$(_pf_count ec2 describe-internet-gateways --region "$PF_REGION" --query 'length(InternetGateways)' --output text)
    albs=$(_pf_count elbv2 describe-load-balancers --region "$PF_REGION" --query 'length(LoadBalancers)' --output text)
    dists=$(_pf_count cloudfront list-distributions --query 'DistributionList.Quantity' --output text)
    _pf_quota_check "VPCs" vpc L-F678F1CE "$vpcs" 1
    _pf_quota_check "Internet gateways" vpc L-A4707A72 "$igws" 1
    _pf_quota_check "Elastic IPs (one for the NAT gateway)" ec2 L-0263D0A3 "$eips" 1
    _pf_quota_check "NAT gateways per availability zone" vpc L-FE5A380F "" 1
    _pf_quota_check "Application Load Balancers" elasticloadbalancing L-53DA6B97 "$albs" 1
    _pf_quota_check "Fargate On-Demand vCPUs" fargate L-3032A538 "" 1
    _pf_quota_check "CloudFront distributions" cloudfront L-24B04930 "$dists" 1
    # The build project uses BUILD_GENERAL1_MEDIUM (infra/aws/modules/build). Documented
    # default 1, but AWS sets it per account and new accounts can start at 0.
    builds=$(_pf_quota codebuild L-2DC20C30)
    if [ -z "$builds" ]; then
      _pf SKIP "CodeBuild concurrent-build quota: not readable. New accounts can start at 0;" \
        "if the first build fails with a quota message, request an increase in Service Quotas."
    elif [ "$builds" -lt 1 ]; then
      _pf FAIL "CodeBuild concurrent builds (Linux/Medium): quota is ${builds}; new accounts can start at 0" \
        "Request an increase: Service Quotas > AWS CodeBuild > \"Concurrently running builds for Linux/Medium environment\"" \
        "(L-2DC20C30), or open an AWS support case. Builds fail until it is at least 1."
    else
      _pf PASS "CodeBuild concurrent builds (Linux/Medium): ${builds}"
    fi

    # 4. Leftovers from an earlier infrastructure in this region: they still cost money.
    if _pf_aws resourcegroupstaggingapi get-resources --region "$PF_REGION" --tag-filters Key=launchpad:infra \
        --query 'ResourceTagMappingList[].Tags[?Key==`launchpad:infra`].Value[]' --output text; then
      local others="" id
      for id in $(printf '%s' "$PF_OUT" | tr '\t' '\n' | sort -u); do
        [ "$id" = "None" ] || [ "$id" = "${LAUNCHPAD_INFRA_ID:-}" ] && continue
        others="${others} ${id}"
      done
      if [ -n "$others" ]; then
        _pf WARN "Resources from other Launchpad infrastructure(s) are still in ${PF_REGION}:${others}" \
          "If those were test runs, Nuke them from the dashboard; 'bash verify_cleanup.sh' lists what is left."
      else
        _pf PASS "No leftovers from earlier Launchpad infrastructures in ${PF_REGION}"
      fi
    else
      _pf SKIP "Leftover check: tagging API not readable"
    fi
    fi

    # 5. The default VPC is not used (Launchpad builds its own 10.0.0.0/16 VPC); report an
    #    overlap only so a later VPC peering plan is not surprised.
    if _pf_aws ec2 describe-vpcs --region "$PF_REGION" --filters Name=cidr,Values=10.0.0.0/16 \
        --query 'Vpcs[].VpcId' --output text && [ -n "$PF_OUT" ] && [ "$PF_OUT" != None ]; then
      _pf INFO "VPC(s) already using 10.0.0.0/16: ${PF_OUT}. No conflict; only matters if you peer them later."
    fi
  fi

  # 6. What this costs while it runs (static, us-east-1 AWS Price List of 2026-12-16; see docs/REAL_RUN.md).
  case "$COMPUTE_TYPE" in
    eks) PF_COST="about \$6/day or more (~\$180/month): EKS control plane (\$2.40/day), nodes, NAT gateway, load balancer" ;;
    *) PF_COST="about \$2.50/day (~\$75/month) for one 0.25 vCPU app and no database: NAT gateway \$1.08, load balancer ~\$0.60, public IPs \$0.36, Fargate \$0.30, Container Insights, logs" ;;
  esac
  _pf INFO "Estimated cost while running: ${PF_COST}." \
    "Prices vary by region and traffic. It starts when provisioning finishes; Nuke stops it."

  echo "Preflight v${PREFLIGHT_VERSION}: ${PF_FAILS} failed, ${PF_WARNS} warning(s)."
  if [ "$PF_FAILS" -gt 0 ]; then
    echo "" >&2
    echo "ERROR: preflight found ${PF_FAILS} problem(s) that would make provisioning fail (see FAIL above)." >&2
    echo "       Nothing was changed in your account. Fix them and re-run the same command." >&2
    echo "       To continue anyway: export LAUNCHPAD_SKIP_PREFLIGHT=1 and re-run." >&2
    exit 1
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

# The infrastructure's deployment region, which the dashboard's command sets. IAM itself
# is global; the preflight checks this region, and the AWS CLI gets it so it never prompts.
REGION_GIVEN="${LAUNCHPAD_REGION:-}"
if [ -n "$REGION_GIVEN" ] && ! printf '%s' "$REGION_GIVEN" | grep -Eq '^[a-z]{2}(-gov)?-[a-z]+-[0-9]$'; then
  echo "ERROR: LAUNCHPAD_REGION '${REGION_GIVEN}' is not an AWS region name (like us-west-2)." >&2
  echo "       Copy the command again from the Launchpad dashboard." >&2
  exit 1
fi
LAUNCHPAD_REGION="${LAUNCHPAD_REGION:-us-east-1}"
# CloudShell's own region (it sets AWS_REGION), kept for the STS fallback below: the console
# opened there, so STS works there even when the deployment region is denied.
CALLER_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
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
  # Retried in CloudShell's own region, then us-east-1: STS's regional endpoint in a region
  # that is not enabled (or that an SCP denies) fails too, and that must reach the
  # preflight's region message, not read as "not logged in".
  if ! ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>"$WORK_DIR/sts.err") &&
     ! ACCOUNT_ID=$(aws sts get-caller-identity --region "$CALLER_REGION" --query Account --output text 2>>"$WORK_DIR/sts.err") &&
     ! ACCOUNT_ID=$(aws sts get-caller-identity --region us-east-1 --query Account --output text 2>>"$WORK_DIR/sts.err"); then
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
if [ -n "$REGION_GIVEN" ]; then
  echo "Deploy region:    ${REGION_GIVEN} (the role itself is global)"
else
  echo "Region:           none (IAM is global)"
fi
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

if [ "$MOCK_MODE" = "1" ]; then
  :
elif [ "${LAUNCHPAD_SKIP_PREFLIGHT:-}" = "1" ]; then
  echo "Account preflight skipped (LAUNCHPAD_SKIP_PREFLIGHT=1)."
elif [ -z "$REGION_GIVEN" ]; then
  echo "Account preflight skipped: LAUNCHPAD_REGION is not set, so the deployment region is unknown."
  echo "  (Commands copied from the Launchpad dashboard set it.)"
else
  _preflight_aws
fi
if [ "${LAUNCHPAD_PREFLIGHT_ONLY:-}" = "1" ]; then
  echo ""
  echo "LAUNCHPAD_PREFLIGHT_ONLY=1: stopping before any change. Nothing was changed in your account."
  exit 0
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
KEPT_TRUST_STATEMENTS=""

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
  # Only an unambiguous match is trusted: exactly one principal, an IAM user, across the
  # AssumeRole statements that carry an ExternalId condition. Anything else (another team's
  # statement, several principals) stays foreign: warned about below, never rebuilt as Launchpad's.
  if [ -z "$PLATFORM_PRINCIPAL_ARN" ]; then
    PRINCIPAL_QUERY="Role.AssumeRolePolicyDocument.Statement[?Effect=='Allow' && Action=='sts:AssumeRole' && Condition.StringEquals.\"sts:ExternalId\"].Principal.AWS"
    _principals=$(aws iam get-role --role-name "${ROLE_NAME}" --query "$PRINCIPAL_QUERY" --output text)
    [ "$_principals" = "None" ] && _principals=""
    # shellcheck disable=SC2086
    PLATFORM_PRINCIPAL_ARN=$(_single_iam_user $_principals)
    if [ -z "$PLATFORM_PRINCIPAL_ARN" ] && [ -n "$_principals" ]; then
      echo "WARNING: could not tell which ExternalId statement on ${ROLE_NAME} is Launchpad's (found: ${_principals})." >&2
      echo "         It is treated as foreign. Copy the setup command again from the dashboard to keep it." >&2
    fi
    unset _principals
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

  # Keyless statements of OTHER Launchpad installs on this role (another issuer, subjects all
  # "infra:<id>", the audience Launchpad mints) are not ours to rewrite: they are carried over
  # unchanged into the new trust policy. Only statements that are neither this run's nor one of
  # these stay "foreign" and are replaced (with the warning below). "infra:" is
  # web_identity_trust.subject_prefix in policy.json (a test pins the equality).
  KEPT_TRUST_STATEMENTS=""
  KEPT_TRUST_COUNT=0
  _other_issuers=$(aws iam get-role --role-name "${ROLE_NAME}" \
    --query "Role.AssumeRolePolicyDocument.Statement[?Effect=='Allow' && Action=='sts:AssumeRoleWithWebIdentity'].Principal.Federated" \
    --output text 2>/dev/null) || _other_issuers=""
  [ "$_other_issuers" = "None" ] && _other_issuers=""
  _seen=" "
  # shellcheck disable=SC2086
  for _arn in $_other_issuers; do
    [ "$_arn" = "$OIDC_PROVIDER_ARN" ] && continue
    case "$_seen" in *" $_arn "*) continue ;; esac
    _seen="$_seen$_arn "
    _host="${_arn#*oidc-provider/}"
    _subs=$(aws iam get-role --role-name "${ROLE_NAME}" \
      --query "Role.AssumeRolePolicyDocument.Statement[?Principal.Federated=='${_arn}' && Effect=='Allow'].Condition.StringEquals.\"${_host}:sub\"" \
      --output text 2>/dev/null) || _subs=""
    [ "$_subs" = "None" ] && _subs=""
    [ -z "$_subs" ] && continue
    _launchpad_only=1
    for _sub in $_subs; do
      case "$_sub" in infra:?*) ;; *) _launchpad_only=0 ;; esac
    done
    [ "$_launchpad_only" = "1" ] || continue
    _statement=$(aws iam get-role --role-name "${ROLE_NAME}" \
      --query "Role.AssumeRolePolicyDocument.Statement[?Principal.Federated=='${_arn}' && Effect=='Allow'] | [0]" \
      --output json 2>/dev/null) || continue
    KEPT_TRUST_STATEMENTS="${KEPT_TRUST_STATEMENTS:+$KEPT_TRUST_STATEMENTS,
    }${_statement}"
    KEPT_TRUST_COUNT=$((KEPT_TRUST_COUNT + 1))
  done
  unset _seen _other_issuers _arn _host _subs _sub _launchpad_only _statement
  FOREIGN_TRUST_STATEMENTS=$((FOREIGN_TRUST_STATEMENTS - KEPT_TRUST_COUNT))
  [ "$FOREIGN_TRUST_STATEMENTS" -lt 0 ] && FOREIGN_TRUST_STATEMENTS=0
  if [ "$KEPT_TRUST_COUNT" -gt 0 ]; then
    echo "Keeping ${KEPT_TRUST_COUNT} trust statement(s) of other Launchpad installs on ${ROLE_NAME} unchanged."
  fi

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
  if [ -n "$KEPT_TRUST_STATEMENTS" ]; then
    statements="${statements},
    ${KEPT_TRUST_STATEMENTS}"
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
# - v14: cloudfront:CreateDistribution has no resource type (AWS Service Authorization Reference), so it moves to Resource "*" together with cloudfront:TagResource (CreateDistributionWithTags authorizes both); the v12 distribution/* grant denied the create. Update, delete, read and untag stay on distribution/*.
# - v15: read-only discovery (docs/DISCOVERY.md). The dashboard's Your cloud page lists the EKS clusters that already exist in your account next to the ECS clusters, databases and load balancers it could already read under ecs:*, rds:*, elasticache:* and elasticloadbalancing:*. eks:ListClusters/DescribeCluster/ListNodegroups/DescribeNodegroup/ListFargateProfiles are granted on every compute type (list and describe only; no cluster access entry, no kubeconfig). The EKS document's Deny no longer covers eks:DescribeCluster on clusters Launchpad did not create, so they can be described too; it still denies every access-entry and access-policy action outside infra-* clusters.
# - v16: read-only discovery, the rest of the account (docs/DISCOVERY.md). The Your cloud page now lists networks (VPCs, subnets, route tables, gateways, endpoints, security groups, NACLs, addresses), EC2 instances, S3 bucket metadata, EBS, ECR, Route53, CloudFront, the Launchpad role and CloudWatch log groups, all under grants the policy already carried (ec2:*, s3:*, ecr:*, logs:*, route53 and cloudfront reads, iam:*). Two reads were missing and are added here, list/describe only: autoscaling:DescribeAutoScalingGroups (Auto Scaling groups beside their instances) and cloudwatch:DescribeAlarms (alarm state in the Observability section). Nothing is created, changed or read beyond that.
# - v17: the EC2 (Docker host) compute target runs your app on an instance Launchpad launches in your account. Launchpad starts the container on it with AWS Systems Manager Run Command: ssm:SendCommand only with the AWS-RunShellScript document and only on instances that carry a launchpad:infra tag (it cannot run a command on any other instance in your account), plus read-only ssm:GetCommandInvocation, ssm:ListCommandInvocations and ssm:DescribeInstanceInformation to wait for the result. ssm:GetParameter is limited to AWS's public Amazon Linux image parameters (/aws/service/ami-amazon-linux-latest/*) so a new instance starts from the current Amazon Linux 2023 image. The instance, security group, instance profile and log group are created under the existing ec2:*, iam:* and logs:* grants. Every compute type requires v17 because the account has one role and one document.
# - v18: cron jobs. A cron app runs on an Amazon EventBridge Scheduler schedule that starts the app's own ECS task, so it fires whether or not Launchpad is up. Launchpad creates, updates and deletes one schedule and one schedule group per cron app (scheduler:CreateSchedule, UpdateSchedule, DeleteSchedule, GetSchedule and the same for schedule groups, plus tagging and reading tags), limited to schedule and schedule-group resources. The role the schedule runs as is created under the existing iam:* grant and can only run that app's task definition. ecs:RunTask and iam:PassRole are already covered by ecs:* and iam:*. Every compute type requires v18 because the account has one role and one document.
# Review before running. To narrow scope, edit launchpad-policy.json before this script runs.
POLICY_VERSION=18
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
        "cloudfront:GetDistribution",
        "cloudfront:GetDistributionConfig",
        "cloudfront:UpdateDistribution",
        "cloudfront:DeleteDistribution",
        "cloudfront:UntagResource",
        "cloudfront:ListTagsForResource"
      ],
      "Resource": "arn:aws:cloudfront::*:distribution/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudfront:CreateDistribution",
        "cloudfront:TagResource",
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
        "eks:ListClusters",
        "eks:DescribeCluster",
        "eks:ListNodegroups",
        "eks:DescribeNodegroup",
        "eks:ListFargateProfiles"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "autoscaling:DescribeAutoScalingGroups",
        "cloudwatch:DescribeAlarms"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:SendCommand"
      ],
      "Resource": [
        "arn:aws:ssm:*:*:document/AWS-RunShellScript"
      ]
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:SendCommand"
      ],
      "Resource": [
        "arn:aws:ec2:*:*:instance/*"
      ],
      "Condition": {
        "StringLike": {
          "ssm:resourceTag/launchpad:infra": "*"
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:GetCommandInvocation",
        "ssm:ListCommandInvocations",
        "ssm:DescribeInstanceInformation"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:GetParameter"
      ],
      "Resource": [
        "arn:aws:ssm:*::parameter/aws/service/ami-amazon-linux-latest/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": [
        "scheduler:CreateSchedule",
        "scheduler:UpdateSchedule",
        "scheduler:DeleteSchedule",
        "scheduler:GetSchedule",
        "scheduler:CreateScheduleGroup",
        "scheduler:DeleteScheduleGroup",
        "scheduler:GetScheduleGroup",
        "scheduler:TagResource",
        "scheduler:UntagResource",
        "scheduler:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:scheduler:*:*:schedule/*",
        "arn:aws:scheduler:*:*:schedule-group/*"
      ]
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
        "cloudfront:GetDistribution",
        "cloudfront:GetDistributionConfig",
        "cloudfront:UpdateDistribution",
        "cloudfront:DeleteDistribution",
        "cloudfront:UntagResource",
        "cloudfront:ListTagsForResource"
      ],
      "Resource": "arn:aws:cloudfront::*:distribution/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "cloudfront:CreateDistribution",
        "cloudfront:TagResource",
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
        "eks:ListClusters",
        "eks:DescribeCluster",
        "eks:ListNodegroups",
        "eks:DescribeNodegroup",
        "eks:ListFargateProfiles"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "autoscaling:DescribeAutoScalingGroups",
        "cloudwatch:DescribeAlarms"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:SendCommand"
      ],
      "Resource": [
        "arn:aws:ssm:*:*:document/AWS-RunShellScript"
      ]
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:SendCommand"
      ],
      "Resource": [
        "arn:aws:ec2:*:*:instance/*"
      ],
      "Condition": {
        "StringLike": {
          "ssm:resourceTag/launchpad:infra": "*"
        }
      }
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:GetCommandInvocation",
        "ssm:ListCommandInvocations",
        "ssm:DescribeInstanceInformation"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ssm:GetParameter"
      ],
      "Resource": [
        "arn:aws:ssm:*::parameter/aws/service/ami-amazon-linux-latest/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": [
        "scheduler:CreateSchedule",
        "scheduler:UpdateSchedule",
        "scheduler:DeleteSchedule",
        "scheduler:GetSchedule",
        "scheduler:CreateScheduleGroup",
        "scheduler:DeleteScheduleGroup",
        "scheduler:GetScheduleGroup",
        "scheduler:TagResource",
        "scheduler:UntagResource",
        "scheduler:ListTagsForResource"
      ],
      "Resource": [
        "arn:aws:scheduler:*:*:schedule/*",
        "arn:aws:scheduler:*:*:schedule-group/*"
      ]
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
        "eks:*AccessPolic*"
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
  # Only when Launchpad says this infrastructure now uses keyless trust. A 2xx without it (an older
  # Launchpad, or a refresh that was recorded but not applied to this infrastructure) keeps the
  # ExternalId, which is only extra trust and is tidied up by a later run.
  if ! printf '%s' "$CALLBACK_BODY" | grep -Eq '"trust_mode"[[:space:]]*:[[:space:]]*"web_identity"'; then
    echo "Launchpad did not confirm keyless trust for this infrastructure; keeping its ExternalId trust for now."
    return 0
  fi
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
