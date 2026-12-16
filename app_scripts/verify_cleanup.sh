#!/bin/bash
# Read-only check for anything Launchpad left behind in YOUR AWS account.
#
# Run it in AWS CloudShell after "Nuke infrastructure" (or after deleting an
# infrastructure) has finished. It never creates, changes or deletes anything: every call
# is a List/Describe/Get. It prints what is still there, marks what still costs money,
# and exits 0 when nothing billable is left, 2 when something is, 3 when a region could not
# be checked (so "nothing left" cannot be claimed).
#
#   bash verify_cleanup.sh                     # every enabled region
#   bash verify_cleanup.sh --regions us-west-2,us-east-1
#   bash verify_cleanup.sh --infra-id <uuid>   # only one infrastructure's resources
#   bash verify_cleanup.sh --cost              # also print the last 3 days of spend by service
set -u

usage() {
  sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

REGIONS=""
INFRA_ID=""
SHOW_COST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --regions) REGIONS="${2:-}"; shift 2 ;;
    --regions=*) REGIONS="${1#*=}"; shift ;;
    --infra-id) INFRA_ID="${2:-}"; shift 2 ;;
    --infra-id=*) INFRA_ID="${1#*=}"; shift ;;
    --cost) SHOW_COST=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown argument: $1" >&2; usage 1 ;;
  esac
done

if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: the AWS CLI ('aws') was not found. Run this in AWS CloudShell." >&2
  exit 1
fi

if ! ACCOUNT_ID=$(aws sts get-caller-identity --region "${AWS_REGION:-us-east-1}" --query Account --output text 2>/dev/null); then
  echo "ERROR: could not read your AWS identity. Run this in AWS CloudShell, or log in first." >&2
  exit 1
fi

# Terraform's default_tags put both of these on every resource Launchpad provisions.
TAG_KEY="launchpad:infra"
if [ -n "$INFRA_ID" ]; then
  TAG_FILTER="Key=${TAG_KEY},Values=${INFRA_ID}"
else
  TAG_FILTER="Key=ManagedBy,Values=launchpad"
fi

BILLABLE=0
SKIPPED_REGIONS=""
FOUND=0

# Resource types that cost money while they exist, matched against the ARN's
# "service:resource-type" prefix. Everything else is listed but not counted.
_is_billable() {
  case "$1" in
    *:ec2:*:natgateway/*|*:ec2:*:elastic-ip/*|*:ec2:*:instance/*|*:ec2:*:volume/*) return 0 ;;
    *:elasticloadbalancing:*:loadbalancer/*) return 0 ;;
    *:ecs:*:service/*|*:ecs:*:task/*) return 0 ;;
    *:rds:*:db:*|*:rds:*:cluster:*|*:elasticache:*|*:docdb:*) return 0 ;;
    *:eks:*:cluster/*|*:eks:*:nodegroup/*) return 0 ;;
    *:cloudfront::*:distribution/*) return 0 ;;
    *:kms:*:key/*|*:secretsmanager:*) return 0 ;;
    *) return 1 ;;
  esac
}

# The tagging API keeps returning some deleted resources for a while (a deleted ECS
# service, a NAT gateway in "deleted" state). Ask the owning service for the ones that
# matter for cost, so a resource that is already gone is not reported as a leftover.
_still_exists() {
  local arn="$1" region="$2" id state
  case "$arn" in
    *:ec2:*:natgateway/*)
      id="${arn##*/}"
      state=$(aws ec2 describe-nat-gateways --region "$region" --nat-gateway-ids "$id" \
        --query 'NatGateways[0].State' --output text 2>/dev/null) || return 1
      [ "$state" != "deleted" ] && [ "$state" != "None" ] ;;
    *:ecs:*:service/*)
      local cluster name
      cluster=$(printf '%s' "$arn" | awk -F/ '{print $(NF-1)}')
      name="${arn##*/}"
      state=$(aws ecs describe-services --region "$region" --cluster "$cluster" --services "$name" \
        --query 'services[0].status' --output text 2>/dev/null) || return 1
      [ "$state" = "ACTIVE" ] || [ "$state" = "DRAINING" ] ;;
    *:kms:*:key/*)
      id="${arn##*/}"
      state=$(aws kms describe-key --region "$region" --key-id "$id" \
        --query 'KeyMetadata.KeyState' --output text 2>/dev/null) || return 0
      if [ "$state" = "PendingDeletion" ]; then return 3; fi
      return 0 ;;
    *) return 0 ;;
  esac
}

_scan_region() {
  local region="$1" arns err rc
  err=$(mktemp)
  if ! arns=$(aws resourcegroupstaggingapi get-resources --region "$region" --tag-filters "$TAG_FILTER" \
      --query 'ResourceTagMappingList[].ResourceARN' --output text 2>"$err"); then
    if grep -qi 'service control policy\|explicit deny' "$err"; then
      SKIPPED_REGIONS="${SKIPPED_REGIONS} ${region}(denied by an SCP)"
    else
      SKIPPED_REGIONS="${SKIPPED_REGIONS} ${region}($(head -c 120 "$err" | tr '\n' ' '))"
    fi
    rm -f "$err"
    return
  fi
  rm -f "$err"
  [ -z "$arns" ] || [ "$arns" = "None" ] && return
  echo ""
  echo "== ${region}"
  local arn
  for arn in $arns; do
    _still_exists "$arn" "$region"
    rc=$?
    if [ "$rc" = "1" ]; then continue; fi
    FOUND=$((FOUND + 1))
    if [ "$rc" = "3" ]; then
      echo "  [scheduled for deletion] $arn"
    elif _is_billable "$arn"; then
      BILLABLE=$((BILLABLE + 1))
      echo "  [COSTS MONEY]            $arn"
    else
      echo "  [left over]              $arn"
    fi
  done
}

if [ -z "$REGIONS" ]; then
  if ! REGIONS=$(aws ec2 describe-regions --region "${AWS_REGION:-us-east-1}" \
      --query 'Regions[].RegionName' --output text 2>/dev/null); then
    echo "ERROR: could not list regions. Pass them explicitly: --regions us-west-2,us-east-1" >&2
    exit 1
  fi
fi
REGIONS=$(printf '%s' "$REGIONS" | tr ',' ' ')

echo "Launchpad cleanup check (read-only)"
echo "AWS account: ${ACCOUNT_ID}"
if [ -n "$INFRA_ID" ]; then echo "Looking for: ${TAG_KEY}=${INFRA_ID}"; else echo "Looking for: ManagedBy=launchpad"; fi

for region in $REGIONS; do
  _scan_region "$region"
done

# us-east-1 also holds the global ones (CloudFront, the ACM certificates CloudFront uses);
# make sure it was scanned even when --regions left it out.
case " $REGIONS " in
  *" us-east-1 "*) ;;
  *) _scan_region us-east-1 ;;
esac

# Global and untagged things the tagging API does not report.
echo ""
echo "== global"
role_state=$(aws iam get-role --role-name LaunchpadDeploymentRole --query 'Role.RoleName' --output text 2>/dev/null || true)
if [ -n "$role_state" ]; then
  echo "  [expected, free]         IAM role LaunchpadDeploymentRole (remove it with delete_aws_role.sh when you are done with Launchpad)"
fi
leftover_roles=$(aws iam list-roles \
  --query "Roles[?ends_with(RoleName, '-ecs-task-exec-role') || ends_with(RoleName, '-build-role') || ends_with(RoleName, '-lambda-exec-role') || ends_with(RoleName, '-ec2-exec-role')].RoleName" \
  --output text 2>/dev/null || true)
for role in $leftover_roles; do
  [ "$role" = "None" ] && continue
  FOUND=$((FOUND + 1))
  echo "  [left over, free]        IAM role $role"
done
# Keyless trust's IAM OIDC provider is named after Launchpad's issuer host. Nuke (last
# infrastructure) and delete_aws_role.sh remove it when they tagged it and no role still
# trusts it, so one that is still here is either still in use or predates the tag.
providers=$(aws iam list-open-id-connect-providers \
  --query "OpenIDConnectProviderList[?contains(Arn, 'launchpad')].Arn" --output text 2>/dev/null || true)
for provider in $providers; do
  [ "$provider" = "None" ] && continue
  FOUND=$((FOUND + 1))
  echo "  [left over, free]        IAM OIDC provider $provider (keyless trust; kept while a role trusts it or if created before policy v13; delete it by hand once nothing here uses Launchpad)"
done
buckets=$(aws s3api list-buckets \
  --query "Buckets[?starts_with(Name, 'launchpad-tf-state-${ACCOUNT_ID}-')].Name" --output text 2>/dev/null || true)
for bucket in $buckets; do
  [ "$bucket" = "None" ] && continue
  FOUND=$((FOUND + 1))
  echo "  [left over, cents/month] S3 bucket $bucket (Terraform state; kept while another infrastructure in this account uses it)"
done

if [ "$SHOW_COST" = "1" ]; then
  echo ""
  echo "== spend, last 3 days: one line per service per day, oldest day first (whole account; Cost Explorer lags by up to a day)"
  start=$(date -u -d '3 days ago' +%Y-%m-%d 2>/dev/null || date -u -v-3d +%Y-%m-%d)
  end=$(date -u +%Y-%m-%d)
  if ! aws ce get-cost-and-usage --region us-east-1 --time-period "Start=${start},End=${end}" \
      --granularity DAILY --metrics UnblendedCost --group-by Type=DIMENSION,Key=SERVICE \
      --query 'ResultsByTime[].Groups[].[Keys[0],Metrics.UnblendedCost.Amount]' \
      --output text 2>/dev/null; then
    echo "  (Cost Explorer not readable: enable it in the Billing console, or skip --cost)"
  fi
fi

echo ""
if [ -n "$SKIPPED_REGIONS" ]; then
  echo "Not checked:${SKIPPED_REGIONS}"
fi
if [ "$BILLABLE" -gt 0 ]; then
  echo "RESULT: ${BILLABLE} billable resource(s) still exist. Run Nuke again from the dashboard, or delete them in the console."
  exit 2
fi
if [ -n "$SKIPPED_REGIONS" ]; then
  echo "RESULT: incomplete. Nothing billable found in the regions checked, but the regions under"
  echo "        'Not checked' were not. Re-run as an administrator, or check them in the console."
  exit 3
fi
if [ "$FOUND" -gt 0 ]; then
  echo "RESULT: nothing billable left. ${FOUND} free leftover(s) listed above."
else
  echo "RESULT: nothing Launchpad-tagged left in the regions checked."
fi
exit 0
