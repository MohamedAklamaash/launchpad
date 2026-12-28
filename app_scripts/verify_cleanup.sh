#!/bin/bash
# Read-only check for anything Launchpad left behind in YOUR AWS account.
#
# Run it in AWS CloudShell after "Delete everything" (Nuke) has finished. It never creates,
# changes or deletes anything: every call is a List/Describe/Get. It prints each leftover,
# what it costs per day while it exists (an estimate at us-east-1 list prices), and the exact
# command that removes it. Exit 0 = nothing billable left, 2 = something billable is left,
# 3 = a region or check could not be run (so "nothing left" cannot be claimed).
#
#   bash verify_cleanup.sh                          # every enabled region
#   bash verify_cleanup.sh --regions us-west-2      # us-east-1 (CloudFront, ACM) is always added
#   bash verify_cleanup.sh --infra-id <uuid>        # only one infrastructure's resources
#   bash verify_cleanup.sh --hostnames app.example.com,www.example.com   # DNS records we wrote
#   bash verify_cleanup.sh --format json            # machine-readable report on stdout
#   bash verify_cleanup.sh --cost                   # also print the last 3 days of spend by service
set -u

usage() {
  sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

REGIONS=""
INFRA_ID=""
HOSTNAMES=""
FORMAT="text"
SHOW_COST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --regions) REGIONS="${2:-}"; shift 2 ;;
    --regions=*) REGIONS="${1#*=}"; shift ;;
    --infra-id) INFRA_ID="${2:-}"; shift 2 ;;
    --infra-id=*) INFRA_ID="${1#*=}"; shift ;;
    --hostnames) HOSTNAMES="${2:-}"; shift 2 ;;
    --hostnames=*) HOSTNAMES="${1#*=}"; shift ;;
    --format) FORMAT="${2:-}"; shift 2 ;;
    --format=*) FORMAT="${1#*=}"; shift ;;
    --cost) SHOW_COST=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown argument: $1" >&2; usage 1 ;;
  esac
done
case "$FORMAT" in text|json) ;; *) echo "--format must be text or json" >&2; exit 1 ;; esac
case "$INFRA_ID" in ""|[0-9a-fA-F-]*) ;; *) echo "--infra-id must be a UUID" >&2; exit 1 ;; esac

if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: the AWS CLI ('aws') was not found. Run this in AWS CloudShell." >&2
  exit 1
fi

if ! ACCOUNT_ID=$(aws sts get-caller-identity --region "${AWS_REGION:-us-east-1}" --query Account --output text 2>/dev/null); then
  echo "ERROR: could not read your AWS identity. Run this in AWS CloudShell, or log in first." >&2
  exit 1
fi

# BEGIN GENERATED resource catalog
# Source: deployment-services/infrastructure-service/api/cloud_providers/aws/teardown/resources.json (prices as of 2026-12). Do not edit by hand.
# Prints: kind|billable(1/0)|usd_per_day|label|manual command template
_resource_info() {
  case "$1" in
    arn:*:ecs:*:*:service/*) printf 'ecs:service|1|0.300|ECS service|aws ecs delete-service --region {region} --cluster {r1} --service {r2} --force\n' ;;
    arn:*:ecs:*:*:task/*) printf 'ecs:task|1|0.300|ECS task|aws ecs stop-task --region {region} --cluster {r1} --task {r2}\n' ;;
    arn:*:ecs:*:*:task-definition/*) printf 'ecs:task-definition|0|0.000|ECS task definition|aws ecs deregister-task-definition --region {region} --task-definition {arn} && aws ecs delete-task-definitions --region {region} --task-definitions {arn}\n' ;;
    arn:*:eks:*:*:nodegroup/*) printf 'eks:nodegroup|1||EKS node group|aws eks delete-nodegroup --region {region} --cluster-name {r1} --nodegroup-name {r2}\n' ;;
    arn:*:eks:*:*:cluster/*) printf 'eks:cluster|1|2.400|EKS cluster|aws eks delete-cluster --region {region} --name {r1}\n' ;;
    arn:*:ecs:*:*:cluster/*) printf 'ecs:cluster|0|0.000|ECS cluster|aws ecs delete-cluster --region {region} --cluster {r1}\n' ;;
    arn:*:cloudfront::*:distribution/*) printf 'cloudfront:distribution|1|0.000|CloudFront distribution|aws cloudfront get-distribution-config --id {r1}  # disable it (console: CloudFront > Distributions > {r1} > Disable), wait for aws cloudfront wait distribution-deployed --id {r1}, then: aws cloudfront delete-distribution --id {r1} --if-match <ETag from get-distribution>\n' ;;
    arn:*:acm:*:*:certificate/*) printf 'acm:certificate|0|0.000|ACM certificate|aws acm delete-certificate --region {region} --certificate-arn {arn}\n' ;;
    arn:*:rds:*:*:db:*) printf 'rds:db|1|0.460|RDS / DocumentDB instance|aws rds delete-db-instance --region {region} --db-instance-identifier {r1} --skip-final-snapshot --delete-automated-backups\n' ;;
    arn:*:rds:*:*:cluster:*) printf 'rds:cluster|1|0.100|DocumentDB / Aurora cluster|aws docdb delete-db-cluster --region {region} --db-cluster-identifier {r1} --skip-final-snapshot\n' ;;
    arn:*:rds:*:*:snapshot:*) printf 'rds:snapshot|1|0.070|RDS snapshot|aws rds delete-db-snapshot --region {region} --db-snapshot-identifier {r1}\n' ;;
    arn:*:rds:*:*:cluster-snapshot:*) printf 'rds:cluster-snapshot|1|0.070|DocumentDB cluster snapshot|aws rds delete-db-cluster-snapshot --region {region} --db-cluster-snapshot-identifier {r1}\n' ;;
    arn:*:rds:*:*:subgrp:*) printf 'rds:subgrp|0|0.000|DB subnet group|aws rds delete-db-subnet-group --region {region} --db-subnet-group-name {r1}\n' ;;
    arn:*:rds:*:*:cluster-pg:*) printf 'rds:cluster-pg|0|0.000|DB cluster parameter group|aws rds delete-db-cluster-parameter-group --region {region} --db-cluster-parameter-group-name {r1}\n' ;;
    arn:*:rds:*:*:pg:*) printf 'rds:pg|0|0.000|DB parameter group|aws rds delete-db-parameter-group --region {region} --db-parameter-group-name {r1}\n' ;;
    arn:*:elasticache:*:*:replicationgroup:*) printf 'elasticache:replicationgroup|1|0.380|ElastiCache replication group|aws elasticache delete-replication-group --region {region} --replication-group-id {r1}\n' ;;
    arn:*:elasticache:*:*:cluster:*) printf 'elasticache:cluster|1|0.380|ElastiCache node|aws elasticache delete-cache-cluster --region {region} --cache-cluster-id {r1}\n' ;;
    arn:*:elasticache:*:*:snapshot:*) printf 'elasticache:snapshot|1|0.010|ElastiCache snapshot|aws elasticache delete-snapshot --region {region} --snapshot-name {r1}\n' ;;
    arn:*:elasticache:*:*:subnetgroup:*) printf 'elasticache:subnetgroup|0|0.000|ElastiCache subnet group|aws elasticache delete-cache-subnet-group --region {region} --cache-subnet-group-name {r1}\n' ;;
    arn:*:elasticloadbalancing:*:*:listener/*) printf 'elasticloadbalancing:listener|0|0.000|Load balancer listener|aws elbv2 delete-listener --region {region} --listener-arn {arn}\n' ;;
    arn:*:elasticloadbalancing:*:*:loadbalancer/*) printf 'elasticloadbalancing:loadbalancer|1|0.540|Load balancer|aws elbv2 delete-load-balancer --region {region} --load-balancer-arn {arn}\n' ;;
    arn:*:elasticloadbalancing:*:*:targetgroup/*) printf 'elasticloadbalancing:targetgroup|0|0.000|Target group|aws elbv2 delete-target-group --region {region} --target-group-arn {arn}\n' ;;
    arn:*:ec2:*:*:instance/*) printf 'ec2:instance|1|0.250|EC2 instance|aws ec2 terminate-instances --region {region} --instance-ids {r1}\n' ;;
    arn:*:ec2:*:*:volume/*) printf 'ec2:volume|1|0.050|EBS volume|aws ec2 delete-volume --region {region} --volume-id {r1}\n' ;;
    arn:*:ec2:*:*:snapshot/*) printf 'ec2:snapshot|1|0.030|EBS snapshot|aws ec2 delete-snapshot --region {region} --snapshot-id {r1}\n' ;;
    arn:*:ec2:*:*:natgateway/*) printf 'ec2:natgateway|1|1.080|NAT gateway|aws ec2 delete-nat-gateway --region {region} --nat-gateway-id {r1}\n' ;;
    arn:*:ec2:*:*:vpc-endpoint/*) printf 'ec2:vpc-endpoint|1|0.240|VPC endpoint|aws ec2 delete-vpc-endpoints --region {region} --vpc-endpoint-ids {r1}\n' ;;
    arn:*:ec2:*:*:elastic-ip/*) printf 'ec2:elastic-ip|1|0.120|Elastic IP|aws ec2 release-address --region {region} --allocation-id {r1}\n' ;;
    arn:*:ec2:*:*:network-interface/*) printf 'ec2:network-interface|0|0.000|Network interface|aws ec2 delete-network-interface --region {region} --network-interface-id {r1}\n' ;;
    arn:*:ec2:*:*:security-group/*) printf 'ec2:security-group|0|0.000|Security group|aws ec2 delete-security-group --region {region} --group-id {r1}\n' ;;
    arn:*:ec2:*:*:route-table/*) printf 'ec2:route-table|0|0.000|Route table|aws ec2 delete-route-table --region {region} --route-table-id {r1}\n' ;;
    arn:*:ec2:*:*:subnet/*) printf 'ec2:subnet|0|0.000|Subnet|aws ec2 delete-subnet --region {region} --subnet-id {r1}\n' ;;
    arn:*:ec2:*:*:internet-gateway/*) printf 'ec2:internet-gateway|0|0.000|Internet gateway|aws ec2 detach-internet-gateway --region {region} --internet-gateway-id {r1} --vpc-id <its vpc> && aws ec2 delete-internet-gateway --region {region} --internet-gateway-id {r1}\n' ;;
    arn:*:ec2:*:*:network-acl/*) printf 'ec2:network-acl|0|0.000|Network ACL|aws ec2 delete-network-acl --region {region} --network-acl-id {r1}\n' ;;
    arn:*:ec2:*:*:vpc/*) printf 'ec2:vpc|0|0.000|VPC|aws ec2 delete-vpc --region {region} --vpc-id {r1}\n' ;;
    arn:*:ec2:*:*:launch-template/*) printf 'ec2:launch-template|0|0.000|Launch template|aws ec2 delete-launch-template --region {region} --launch-template-id {r1}\n' ;;
    arn:*:ec2:*:*:key-pair/*) printf 'ec2:key-pair|0|0.000|Key pair|aws ec2 delete-key-pair --region {region} --key-pair-id {r1}\n' ;;
    arn:*:ecr:*:*:repository/*) printf 'ecr:repository|1|0.010|ECR repository|aws ecr delete-repository --region {region} --repository-name {r1} --force\n' ;;
    arn:*:codebuild:*:*:project/*) printf 'codebuild:project|0|0.000|CodeBuild project|aws codebuild delete-project --region {region} --name {r1}\n' ;;
    arn:*:s3:::*) printf 's3:bucket|1|0.010|S3 bucket|aws s3api delete-objects ... for every version (or empty it in the console), then: aws s3api delete-bucket --bucket {r1}\n' ;;
    arn:*:logs:*:*:log-group:*) printf 'logs:log-group|1|0.001|CloudWatch log group|aws logs delete-log-group --region {region} --log-group-name {r1}\n' ;;
    arn:*:secretsmanager:*:*:secret:*) printf 'secretsmanager:secret|1|0.013|Secrets Manager secret|aws secretsmanager delete-secret --region {region} --secret-id {arn} --force-delete-without-recovery\n' ;;
    arn:*:kms:*:*:key/*) printf 'kms:key|1|0.033|KMS key|aws kms schedule-key-deletion --region {region} --key-id {r1} --pending-window-in-days 7\n' ;;
    arn:*:dynamodb:*:*:table/*) printf 'dynamodb:table|1|0.001|DynamoDB table|aws dynamodb delete-table --region {region} --table-name {r1}\n' ;;
    arn:*:iam::*:role/*) printf 'iam:role|0|0.000|IAM role|aws iam list-attached-role-policies --role-name {r1}  # detach each, delete inline policies, then: aws iam delete-role --role-name {r1}\n' ;;
    arn:*:iam::*:instance-profile/*) printf 'iam:instance-profile|0|0.000|IAM instance profile|aws iam delete-instance-profile --instance-profile-name {r1}\n' ;;
    arn:*:iam::*:policy/*) printf 'iam:policy|0|0.000|IAM policy|aws iam delete-policy --policy-arn {arn}\n' ;;
    arn:*:iam::*:oidc-provider/*) printf 'iam:oidc-provider|0|0.000|IAM OIDC provider|aws iam delete-open-id-connect-provider --open-id-connect-provider-arn {arn}\n' ;;
    arn:*:route53:::hostedzone/*) printf 'route53:hostedzone|1|0.017|Route 53 hosted zone|aws route53 delete-hosted-zone --id {r1}\n' ;;
    *) printf 'unknown|1||Resource of an unlisted kind|open it in the AWS console (Resource Groups & Tag Editor) and delete it\n' ;;
  esac
}
# END GENERATED resource catalog

# Every resource Launchpad creates carries launchpad:infra=<id> and ManagedBy=launchpad.
TAG_KEY="launchpad:infra"
if [ -n "$INFRA_ID" ]; then
  TAG_FILTER="Key=${TAG_KEY},Values=${INFRA_ID}"
  # Same as api/common/naming.py environment_name(): names AWS gives things it creates for us.
  ENV_PREFIX="infra-$(printf '%s' "$INFRA_ID" | cut -c1-8)-$(printf '%s' "$INFRA_ID" | md5sum | cut -c1-8)"
else
  TAG_FILTER="Key=ManagedBy,Values=launchpad"
  ENV_PREFIX="infra-"
fi

BILLABLE=0
FOUND=0
UNPRICED=0
USD_MILLIS=0
SKIPPED=""
CHECKED=""
REPORT="$(mktemp)"
trap 'rm -f "$REPORT"' EXIT

# One leftover: status (present|scheduled|expected|dangling), kind, label, region, id,
# billable (1/0), usd_per_day ("" = unknown), manual command, note.
_record() {
  # The same resource can come from the tagging API and a name probe: count it once.
  if cut -d $'\x1f' -f5 "$REPORT" | grep -qxF -- "$5"; then return 0; fi
  local IFS=$'\x1f'
  printf '%s\n' "$*" >> "$REPORT"
  FOUND=$((FOUND + 1))
  if [ "$1" = "present" ] && [ "$6" = "1" ]; then
    BILLABLE=$((BILLABLE + 1))
    if [ -z "$7" ]; then
      UNPRICED=$((UNPRICED + 1))
    else
      USD_MILLIS=$((USD_MILLIS + $(printf '%s' "$7" | tr -d '.' | sed 's/^0*//;s/^$/0/')))
    fi
  fi
}

_skip() {
  SKIPPED="${SKIPPED} $1"
}

# Expands {region} {arn} {r1} {r2} {r3} in a catalog command template for one ARN:
# r1..r3 are the resource path after its type ("service/<cluster>/<name>": r1=cluster,
# r2=name); for "type:name" ARNs r1 is the whole name.
_manual_for() {
  local template="$1" arn="$2" region="$3" res rest before_slash before_colon r1 r2="" r3=""
  res="${arn#*:*:*:*:*:}"
  before_slash="${res%%/*}"
  before_colon="${res%%:*}"
  case "$arn" in
    arn:*:s3:::*) r1="$res" ;;
    *)
      if [ "${#before_slash}" -lt "${#before_colon}" ]; then
        rest="${res#*/}"
        r1="${rest%%/*}"
        case "$rest" in */*) rest="${rest#*/}"; r2="${rest%%/*}" ;; esac
        case "$rest" in */*) r3="${rest#*/}" ;; esac
      else
        rest="${res#*:}"
        r1="${rest%:\*}"
      fi ;;
  esac
  template="${template//\{region\}/$region}"
  template="${template//\{arn\}/$arn}"
  template="${template//\{r1\}/$r1}"
  template="${template//\{r2\}/$r2}"
  template="${template//\{r3\}/$r3}"
  printf '%s' "$template"
}

# The tagging API keeps returning some deleted resources for a while (a deleted ECS service,
# a NAT gateway in "deleted" state). Ask the owning service, so a resource that is already gone
# is not reported. Returns 0 = exists, 1 = gone, 3 = scheduled for deletion by AWS (free).
_still_exists() {
  local arn="$1" region="$2" id state
  id="${arn##*/}"
  case "$arn" in
    *:ec2:*:natgateway/*)
      state=$(aws ec2 describe-nat-gateways --region "$region" --nat-gateway-ids "$id" \
        --query 'NatGateways[0].State' --output text 2>/dev/null) || return 1
      [ "$state" != "deleted" ] && [ "$state" != "None" ] ;;
    *:ec2:*:instance/*)
      state=$(aws ec2 describe-instances --region "$region" --instance-ids "$id" \
        --query 'Reservations[0].Instances[0].State.Name' --output text 2>/dev/null) || return 1
      [ "$state" != "terminated" ] && [ "$state" != "None" ] ;;
    *:ecs:*:service/*)
      local cluster
      cluster=$(printf '%s' "$arn" | awk -F/ '{print $(NF-1)}')
      state=$(aws ecs describe-services --region "$region" --cluster "$cluster" --services "$id" \
        --query 'services[0].status' --output text 2>/dev/null) || return 1
      [ "$state" = "ACTIVE" ] || [ "$state" = "DRAINING" ] ;;
    *:ecs:*:cluster/*)
      state=$(aws ecs describe-clusters --region "$region" --clusters "$arn" \
        --query 'clusters[0].status' --output text 2>/dev/null) || return 1
      [ "$state" != "INACTIVE" ] && [ "$state" != "None" ] ;;
    *:ecs:*:task-definition/*)
      state=$(aws ecs describe-task-definition --region "$region" --task-definition "$arn" \
        --query 'taskDefinition.status' --output text 2>/dev/null) || return 1
      [ "$state" != "DELETE_IN_PROGRESS" ] ;;
    *:kms:*:key/*)
      state=$(aws kms describe-key --region "$region" --key-id "$id" \
        --query 'KeyMetadata.KeyState' --output text 2>/dev/null) || return 0
      if [ "$state" = "PendingDeletion" ]; then return 3; fi
      return 0 ;;
    *:secretsmanager:*:secret:*)
      state=$(aws secretsmanager describe-secret --region "$region" --secret-id "$arn" \
        --query 'DeletedDate' --output text 2>/dev/null) || return 1
      if [ -n "$state" ] && [ "$state" != "None" ]; then return 3; fi
      return 0 ;;
    *) return 0 ;;
  esac
}

_classify() {
  local arn="$1" region="$2" status="$3" info kind billable usd label manual
  info=$(_resource_info "$arn")
  IFS='|' read -r kind billable usd label manual <<< "$info"
  # AWS deletes it on its own schedule and stops charging for it meanwhile.
  [ "$status" = "scheduled" ] && { billable=0; usd="0.000"; }
  _record "$status" "$kind" "$label" "$region" "$arn" "$billable" "$usd" "$(_manual_for "$manual" "$arn" "$region")" ""
}

_scan_tagged() {
  local region="$1" arns err rc arn
  err=$(mktemp)
  if ! arns=$(aws resourcegroupstaggingapi get-resources --region "$region" --tag-filters "$TAG_FILTER" \
      --query 'ResourceTagMappingList[].ResourceARN' --output text 2>"$err"); then
    if grep -qi 'service control policy\|explicit deny' "$err"; then
      _skip "${region}(denied by an SCP)"
    else
      _skip "${region}($(head -c 120 "$err" | tr '\n' ' '))"
    fi
    rm -f "$err"
    return 1
  fi
  rm -f "$err"
  [ -z "$arns" ] || [ "$arns" = "None" ] && return 0
  for arn in $arns; do
    _still_exists "$arn" "$region"
    rc=$?
    case "$rc" in
      1) ;;
      3) _classify "$arn" "$region" scheduled ;;
      *) _classify "$arn" "$region" present ;;
    esac
  done
  return 0
}

# Runs one read-only probe; on failure the region counts as not fully checked.
_probe() {
  local region="$1" what="$2" out
  shift 2
  if out=$("$@" 2>&1); then
    [ "$out" = "None" ] && out=""
    printf '%s' "$out"
    return 0
  fi
  case "$out" in
    *NotFound*|*NoSuchEntity*) return 0 ;;
  esac
  _skip "${region}(${what}: $(printf '%s' "$out" | head -c 80 | tr '\n\t' '  '))"
  return 1
}

# Things AWS creates for us without our tags, or that outlive the tagged resource.
_scan_untagged() {
  local region="$1" names name
  names=$(_probe "$region" "rds snapshots" aws rds describe-db-snapshots --region "$region" --snapshot-type manual \
    --query "DBSnapshots[?starts_with(DBSnapshotIdentifier, 'lp-final-')].DBSnapshotArn" --output text) || true
  for name in $names; do _classify "$name" "$region" present; done
  names=$(_probe "$region" "cluster snapshots" aws rds describe-db-cluster-snapshots --region "$region" --snapshot-type manual \
    --query "DBClusterSnapshots[?starts_with(DBClusterSnapshotIdentifier, 'lp-final-')].DBClusterSnapshotArn" --output text) || true
  for name in $names; do _classify "$name" "$region" present; done
  names=$(_probe "$region" "retained backups" aws rds describe-db-instance-automated-backups --region "$region" \
    --query "DBInstanceAutomatedBackups[?Status=='retained' && starts_with(DBInstanceIdentifier, '${ENV_PREFIX}')].DBInstanceAutomatedBackupsArn" --output text) || true
  for name in $names; do
    _record present "rds:auto-backup" "Retained RDS automated backup" "$region" "$name" 1 "0.070" \
      "aws rds delete-db-instance-automated-backup --region ${region} --db-instance-automated-backups-arn ${name}" ""
  done
  # Elastic IPs straight from EC2: some tagging indexes (Floci) leave them out.
  names=$(_probe "$region" "elastic ips" aws ec2 describe-addresses --region "$region" \
    --filters "Name=tag:${TAG_FILTER#Key=}" --query 'Addresses[].AllocationId' --output text) || true
  for name in $names; do
    _classify "arn:aws:ec2:${region}:${ACCOUNT_ID}:elastic-ip/${name}" "$region" present
  done
  names=$(_probe "$region" "codebuild" aws codebuild list-projects --region "$region" \
    --query "projects[?starts_with(@, 'launchpad-build-')]" --output text) || true
  for name in $names; do
    [ -n "$INFRA_ID" ] && [ "$name" != "launchpad-build-${INFRA_ID}" ] && continue
    _classify "arn:aws:codebuild:${region}:${ACCOUNT_ID}:project/${name}" "$region" present
  done
  local prefix
  for prefix in "/aws/codebuild/launchpad-build-${INFRA_ID}" "/aws/eks/${ENV_PREFIX}" \
      "/aws/containerinsights/${ENV_PREFIX}" "/aws/ecs/containerinsights/${ENV_PREFIX}"; do
    names=$(_probe "$region" "log groups" aws logs describe-log-groups --region "$region" \
      --log-group-name-prefix "$prefix" --query 'logGroups[].logGroupName' --output text) || true
    for name in $names; do
      _classify "arn:aws:logs:${region}:${ACCOUNT_ID}:log-group:${name}" "$region" present
    done
  done
  # Application task log groups (/ecs/<app>-<id>-task): the deployer creates them outside Terraform
  # and untagged, so only their name pattern finds them. They store logs, which bill.
  names=$(_probe "$region" "app log groups" aws logs describe-log-groups --region "$region" \
    --log-group-name-prefix "/ecs/" --query 'logGroups[].logGroupName' --output text) || true
  for name in $names; do
    case "$name" in
      /ecs/*-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-task)
        _record present "logs:log-group" "CloudWatch log group (application task logs)" "$region" \
          "arn:aws:logs:${region}:${ACCOUNT_ID}:log-group:${name}" 1 "0.001" \
          "aws logs delete-log-group --region ${region} --log-group-name ${name}" \
          "named like a Launchpad task definition; left behind by an application delete" ;;
    esac
  done
  # ECS clusters by name: an empty cluster is free and the tagging index can lag or miss it.
  names=$(_probe "$region" "ecs clusters" aws ecs list-clusters --region "$region" \
    --query "clusterArns[?contains(@, '${ENV_PREFIX}')]" --output text) || true
  for name in $names; do
    _still_exists "$name" "$region" || continue
    _classify "$name" "$region" present
  done
  names=$(_probe "$region" "lock table" aws dynamodb describe-table --region "$region" \
    --table-name "launchpad-tf-locks-${ACCOUNT_ID}-${region}" --query 'Table.TableArn' --output text) || true
  for name in $names; do
    _record expected "dynamodb:table" "Terraform lock table" "$region" "$name" 0 "0.000" \
      "aws dynamodb delete-table --region ${region} --table-name launchpad-tf-locks-${ACCOUNT_ID}-${region}" \
      "shared by every infrastructure in this account and region; Nuke of the last one deletes it"
  done
}

_scan_region() {
  local region="$1"
  case " $CHECKED " in *" $region "*) return ;; esac
  if _scan_tagged "$region"; then
    _scan_untagged "$region"
    CHECKED="${CHECKED} ${region}"
  fi
}

# DNS records Launchpad wrote for custom domains (an alias/CNAME and the ACM validation
# CNAME). Free, but a record pointing at a deleted CloudFront distribution can be taken over.
_scan_dns() {
  local zones zone zone_name host records
  # shellcheck disable=SC2016  # backticks are a JMESPath literal
  zones=$(_probe global "route53 zones" aws route53 list-hosted-zones \
    --query 'HostedZones[?Config.PrivateZone==`false`].[Id,Name]' --output text) || return
  for host in $(printf '%s' "$HOSTNAMES" | tr ',' ' '); do
    host="${host%.}"
    while IFS=$'\t' read -r zone zone_name; do
      [ -z "$zone" ] && continue
      zone_name="${zone_name%.}"
      case "$host" in "$zone_name"|*".$zone_name") ;; *) continue ;; esac
      records=$(_probe global "route53 records" aws route53 list-resource-record-sets --hosted-zone-id "$zone" \
        --query "ResourceRecordSets[?Name=='${host}.' || (Type=='CNAME' && starts_with(Name, '_') && ends_with(Name, '.${host}.'))].[Name,Type]" \
        --output text) || continue
      local rname rtype
      while IFS=$'\t' read -r rname rtype; do
        [ -z "$rname" ] && continue
        _record dangling "route53:record" "DNS record (${rtype})" global "${zone##*/}/${rname}" 0 "0.000" \
          "aws route53 change-resource-record-sets --hosted-zone-id ${zone##*/} --change-batch '<DELETE ${rname} ${rtype}: copy the record from list-resource-record-sets>'" \
          "points at something Launchpad deleted; remove it so nobody can take the name over"
      done <<< "$records"
    done <<< "$zones"
  done
}

_scan_global() {
  local role_state roles role providers provider buckets bucket
  role_state=$(aws iam get-role --role-name LaunchpadDeploymentRole --query 'Role.RoleName' --output text 2>/dev/null || true)
  if [ -n "$role_state" ] && [ "$role_state" != "None" ]; then
    _record expected "iam:role" "IAM role" global LaunchpadDeploymentRole 0 "0.000" \
      "LAUNCHPAD_REMOVE_ALL=1 bash delete_aws_role.sh" "Launchpad's access; remove it with delete_aws_role.sh when you are done with Launchpad"
  fi
  roles=$(_probe global "iam roles" aws iam list-roles \
    --query "Roles[?starts_with(RoleName, 'launchpad-codebuild-role-') || ends_with(RoleName, '-ecs-task-exec-role') || ends_with(RoleName, '-build-role') || ends_with(RoleName, '-lambda-exec-role') || ends_with(RoleName, '-ec2-exec-role')].RoleName" \
    --output text) || true
  for role in $roles; do
    [ -n "$INFRA_ID" ] && case "$role" in *"$INFRA_ID"*|"$ENV_PREFIX"*) ;; *) continue ;; esac
    _classify "arn:aws:iam::${ACCOUNT_ID}:role/${role}" global present
  done
  # Keyless trust's IAM OIDC provider is named after Launchpad's issuer host, whatever that host
  # is for the Launchpad you use: it is recognised by the tag create_aws_role.sh puts on it
  # (launchpad:managed-by), by LaunchpadDeploymentRole trusting it, or (created before the tag)
  # by 'launchpad' in its name. Your own providers (GitHub Actions, ...) are never listed. Nuke
  # (last infrastructure) and delete_aws_role.sh remove it when no role still trusts it.
  local trusted tags ours
  # One row per trust statement (the ExternalId statement has no Federated principal: "None").
  trusted=$(_probe global "role trust" aws iam get-role --role-name LaunchpadDeploymentRole \
    --query 'Role.AssumeRolePolicyDocument.Statement[].Principal.Federated' --output text | tr '\n\t' '  ') || true
  providers=$(_probe global "oidc providers" aws iam list-open-id-connect-providers \
    --query "OpenIDConnectProviderList[].Arn" --output text) || true
  for provider in $providers; do
    ours=0
    case " $trusted " in *" $provider "*) ours=1 ;; esac
    case "$provider" in *launchpad*) ours=1 ;; esac
    if [ "$ours" = 0 ]; then
      tags=$(_probe global "oidc provider tags" aws iam list-open-id-connect-provider-tags \
        --open-id-connect-provider-arn "$provider" --query "Tags[?Key=='launchpad:managed-by'].Value" --output text) || true
      [ -n "$tags" ] && ours=1
    fi
    [ "$ours" = 1 ] || continue
    _record expected "iam:oidc-provider" "IAM OIDC provider" global "$provider" 0 "0.000" \
      "LAUNCHPAD_REMOVE_ALL=1 bash delete_aws_role.sh" \
      "keyless trust; kept while a role trusts it or if created before policy v13"
  done
  buckets=$(_probe global "s3 buckets" aws s3api list-buckets \
    --query "Buckets[?starts_with(Name, 'launchpad-tf-state-${ACCOUNT_ID}-')].Name" --output text) || true
  for bucket in $buckets; do
    _record expected "s3:bucket" "S3 bucket (Terraform state)" global "$bucket" 0 "0.000" \
      "LAUNCHPAD_REMOVE_ALL=1 bash delete_aws_role.sh" \
      "cents per month; kept while another infrastructure in this account uses it"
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

[ "$FORMAT" = "text" ] && {
  echo "Launchpad cleanup check (read-only)"
  echo "AWS account: ${ACCOUNT_ID}"
  if [ -n "$INFRA_ID" ]; then echo "Looking for: ${TAG_KEY}=${INFRA_ID}"; else echo "Looking for: ManagedBy=launchpad"; fi
}

for region in $REGIONS; do
  _scan_region "$region"
done
# us-east-1 also holds the global ones (CloudFront, the ACM certificates CloudFront uses).
_scan_region us-east-1
_scan_global
[ -n "$HOSTNAMES" ] && _scan_dns

USD_TOTAL=$(printf '%d.%03d' $((USD_MILLIS / 1000)) $((USD_MILLIS % 1000)))
if [ "$BILLABLE" -gt 0 ]; then RESULT="billable"
elif [ -n "$SKIPPED" ]; then RESULT="incomplete"
else RESULT="clean"; fi

_json_str() {
  local s="$1"
  s="${s//\\/\\\\}"; s="${s//\"/\\\"}"
  printf '"%s"' "$s"
}

_json_list() {
  local first=1 item
  printf '['
  for item in $1; do
    [ "$first" = "1" ] || printf ','
    first=0
    _json_str "$item"
  done
  printf ']'
}

if [ "$FORMAT" = "json" ]; then
  printf '{"checker":"customer_script","account":%s,"infra_id":%s,"result":%s,' \
    "$(_json_str "$ACCOUNT_ID")" "$(_json_str "$INFRA_ID")" "$(_json_str "$RESULT")"
  printf '"ok":%s,"usd_per_day_total":%s,"unpriced_billable":%d,' \
    "$([ "$RESULT" = "clean" ] && echo true || echo false)" "$USD_TOTAL" "$UNPRICED"
  printf '"checked_scopes":%s,"unchecked_scopes":%s,"leftovers":[' "$(_json_list "$CHECKED")" "$(_json_list "$SKIPPED")"
  first=1
  while IFS=$'\x1f' read -r status kind label region id billable usd manual note; do
    [ "$first" = "1" ] || printf ','
    first=0
    case "$status" in scheduled|expected) state="retained" ;; *) state="present" ;; esac
    printf '{"status":%s,"class":%s,"kind":%s,"label":%s,"location":%s,"id":%s,"billable":%s,"usd_per_day":%s,"manual_commands":[%s],"reason":%s}' \
      "$(_json_str "$state")" "$(_json_str "$status")" "$(_json_str "$kind")" "$(_json_str "$label")" "$(_json_str "$region")" \
      "$(_json_str "$id")" "$([ "$billable" = "1" ] && echo true || echo false)" "${usd:-null}" \
      "$(_json_str "$manual")" "$(_json_str "$note")"
  done < "$REPORT"
  printf ']}\n'
else
  current=""
  while IFS=$'\x1f' read -r status kind label region id billable usd manual note; do
    if [ "$region" != "$current" ]; then echo ""; echo "== ${region}"; current="$region"; fi
    case "$status" in
      scheduled) tag="[scheduled for deletion]" ;;
      expected) tag="[expected, free]       " ;;
      dangling) tag="[left over, free, DNS] " ;;
      *) if [ "$billable" = "1" ]; then tag="[COSTS MONEY]          "; else tag="[left over, free]       "; fi ;;
    esac
    price=""
    if [ "$status" = "present" ] && [ "$billable" = "1" ]; then
      case "$usd" in
        "") price=" (cost depends on size)" ;;
        0.000) price=" (charged per use)" ;;
        *) price=" ~\$${usd}/day" ;;
      esac
    fi
    echo "  ${tag} ${label}: ${id}${price}"
    [ -n "$note" ] && echo "      ${note}"
    if [ "$status" = "present" ] || [ "$status" = "dangling" ]; then echo "      remove: ${manual}"; fi
  done < "$REPORT"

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
  [ -n "$SKIPPED" ] && echo "Not checked:${SKIPPED}"
  if [ "$RESULT" = "billable" ]; then
    extra=""
    [ "$UNPRICED" -gt 0 ] && extra=", plus ${UNPRICED} whose cost depends on size"
    echo "RESULT: ${BILLABLE} billable resource(s) still exist, about \$${USD_TOTAL}/day${extra}."
    echo "        Run Delete everything again from the dashboard, or run the 'remove:' commands above."
  elif [ "$RESULT" = "incomplete" ]; then
    echo "RESULT: incomplete. Nothing billable found where checked, but the checks under"
    echo "        'Not checked' did not run. Re-run as an administrator, or check them in the console."
  elif [ "$FOUND" -gt 0 ]; then
    echo "RESULT: nothing billable left. ${FOUND} free leftover(s) listed above."
  else
    echo "RESULT: nothing Launchpad-tagged left in the regions checked."
  fi
fi

case "$RESULT" in
  billable) exit 2 ;;
  incomplete) exit 3 ;;
esac
exit 0
