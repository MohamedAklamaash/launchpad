#!/bin/bash
# shellcheck disable=SC2016  # the grep patterns match a literal "$" in the output
# verify_cleanup.sh against a stubbed AWS CLI: it must report billable leftovers (exit 2) with a
# per-day price and the exact command that removes each, skip resources the tagging API still
# lists after deletion, treat KMS keys / secrets pending deletion as free, find untagged
# leftovers (final DB snapshots, CodeBuild, cluster log groups, DNS records we wrote), emit a
# JSON report, survive an SCP-denied region, and make no mutating call.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../verify_cleanup.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin"

cat > "$WORK/bin/aws" <<'STUB'
#!/bin/bash
echo "$*" >> "$FAKE_LOG"
region=""
prev=""
for a in "$@"; do
  [ "$prev" = "--region" ] && region="$a"
  prev="$a"
done
case "$1 $2" in
  "sts get-caller-identity") echo "111122223333" ;;
  "ec2 describe-regions") echo "us-west-2 eu-central-1 us-east-1" ;;
  "resourcegroupstaggingapi get-resources")
    case "$region" in
      us-west-2)
        [ "${FAKE_CLEAN:-0}" = "1" ] && { echo "None"; exit 0; }
        printf '%s\t%s\t%s\t%s\t%s\n' \
          "arn:aws:ec2:us-west-2:111122223333:natgateway/nat-live" \
          "arn:aws:ec2:us-west-2:111122223333:natgateway/nat-gone" \
          "arn:aws:ecs:us-west-2:111122223333:service/env-cluster/gone-svc" \
          "arn:aws:kms:us-west-2:111122223333:key/k-pending" \
          "arn:aws:logs:us-west-2:111122223333:log-group:/ecs/app"
        printf '%s\t%s\t%s\n' \
          "arn:aws:secretsmanager:us-west-2:111122223333:secret:db-pw-AbCd" \
          "arn:aws:ecs:us-west-2:111122223333:service/env-cluster/live-svc" \
          "arn:aws:mystery:us-west-2:111122223333:widget/w-1" ;;
      eu-central-1)
        echo "An error occurred (AccessDeniedException) when calling the GetResources operation: User is not authorized with an explicit deny in a service control policy" >&2
        exit 254 ;;
      *) echo "None" ;;
    esac ;;
  "ec2 describe-nat-gateways")
    case "$*" in *nat-live*) echo "available" ;; *) echo "deleted" ;; esac ;;
  "ecs describe-services") case "$*" in *live-svc*) echo "ACTIVE" ;; *) echo "INACTIVE" ;; esac ;;
  "ecs list-clusters")
    [ "$region" = "us-west-2" ] && [ "${FAKE_CLEAN:-0}" != "1" ] && { echo "arn:aws:ecs:us-west-2:111122223333:cluster/infra-abc-123-cluster"; exit 0; }
    echo "None" ;;
  "ecs describe-clusters") echo "ACTIVE" ;;
  "secretsmanager describe-secret") echo "2026-12-16T10:00:00Z" ;;
  "rds describe-db-snapshots")
    [ "$region" = "us-west-2" ] && [ "${FAKE_CLEAN:-0}" != "1" ] && { echo "arn:aws:rds:us-west-2:111122223333:snapshot:lp-final-0193"; exit 0; }
    echo "None" ;;
  "rds describe-db-cluster-snapshots"|"rds describe-db-instance-automated-backups") echo "None" ;;
  "ec2 describe-addresses")
    case "$region $*" in
      "us-west-2 "*"Name=tag:ManagedBy,Values=launchpad"*) [ "${FAKE_CLEAN:-0}" = "1" ] && { echo "None"; exit 0; }; echo "eipalloc-stray" ;;
      *) echo "None" ;;
    esac ;;
  "codebuild list-projects")
    [ "$region" = "us-west-2" ] && [ "${FAKE_CLEAN:-0}" != "1" ] && { echo "launchpad-build-abc"; exit 0; }
    echo "None" ;;
  "logs describe-log-groups")
    case "$region $*" in
      "us-west-2 "*"/aws/eks/infra-"*) [ "${FAKE_CLEAN:-0}" = "1" ] && { echo "None"; exit 0; }; echo "/aws/eks/infra-abc-123/cluster" ;;
      "us-west-2 "*"--log-group-name-prefix /ecs/"*) [ "${FAKE_CLEAN:-0}" = "1" ] && { echo "None"; exit 0; }; echo "/ecs/hello-aws-615897c7-task /ecs/customer-own-logs" ;;
      *) echo "None" ;;
    esac ;;
  "dynamodb describe-table")
    [ "$region" = "us-west-2" ] && { echo "arn:aws:dynamodb:us-west-2:111122223333:table/launchpad-tf-locks-111122223333-us-west-2"; exit 0; }
    echo "An error occurred (ResourceNotFoundException) when calling the DescribeTable operation: Requested resource not found" >&2
    exit 254 ;;
  "route53 list-hosted-zones") printf '/hostedzone/Z123\texample.com.\n' ;;
  "route53 list-resource-record-sets")
    printf 'app.example.com.\tA\n_abc.app.example.com.\tCNAME\n' ;;
  "kms describe-key") echo "PendingDeletion" ;;
  "iam get-role") case "$*" in *Federated*) printf 'None\narn:aws:iam::111122223333:oidc-provider/18-218-113-216.sslip.io\n' ;; *) echo "LaunchpadDeploymentRole" ;; esac ;;
  "iam list-roles") echo "None" ;;
  "iam list-open-id-connect-providers")
    printf '%s\t%s\t%s\t%s\n' "arn:aws:iam::111122223333:oidc-provider/launchpad1.example.com" \
      "arn:aws:iam::111122223333:oidc-provider/18-218-113-216.sslip.io" \
      "arn:aws:iam::111122223333:oidc-provider/lp-tagged.example.net" \
      "arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com" ;;
  "iam list-open-id-connect-provider-tags") case "$*" in *lp-tagged*) echo "create_aws_role.sh" ;; *) echo "None" ;; esac ;;
  "s3api list-buckets") echo "None" ;;
  *) echo "unexpected call: $*" >&2; exit 99 ;;
esac
STUB
chmod +x "$WORK/bin/aws"

export PATH="$WORK/bin:$PATH"
export FAKE_LOG="$WORK/calls.log"
fail() { echo "FAIL: $*" >&2; echo "--- output"; cat "$WORK/out" >&2; exit 1; }

set +e
bash "$SCRIPT" > "$WORK/out" 2>&1
rc=$?
set -e
[ "$rc" = "2" ] || fail "expected exit 2 with a live NAT gateway, got $rc"
grep -q 'COSTS MONEY.*nat-live ~\$1.080/day' "$WORK/out" || fail "live NAT gateway not reported as billable with its price"
grep -q 'remove: aws ec2 delete-nat-gateway --region us-west-2 --nat-gateway-id nat-live' "$WORK/out" || fail "no removal command for the NAT gateway"
grep -q 'remove: aws ecs delete-service --region us-west-2 --cluster env-cluster --service live-svc --force' "$WORK/out" || fail "ECS service command not expanded"
grep -q 'scheduled for deletion.*db-pw-AbCd' "$WORK/out" || fail "secret pending deletion not shown as scheduled"
grep -q 'COSTS MONEY.*Resource of an unlisted kind.*widget/w-1' "$WORK/out" || fail "an unknown kind must count as billable"
grep -q 'COSTS MONEY.*RDS snapshot.*lp-final-0193' "$WORK/out" || fail "untagged final DB snapshot not found"
grep -q 'remove: aws rds delete-db-snapshot --region us-west-2 --db-snapshot-identifier lp-final-0193' "$WORK/out" || fail "snapshot command wrong"
grep -q 'left over, free.*CodeBuild project.*launchpad-build-abc' "$WORK/out" || fail "untagged CodeBuild project not found"
grep -q 'remove: aws logs delete-log-group --region us-west-2 --log-group-name /aws/eks/infra-abc-123/cluster' "$WORK/out" || fail "EKS log group not found"
grep -q 'expected, free.*Terraform lock table' "$WORK/out" || fail "lock table not listed"
grep -q 'COSTS MONEY.*Elastic IP.*elastic-ip/eipalloc-stray ~\$0.120/day' "$WORK/out" || fail "untagged-index Elastic IP not found"
[ "$(grep -c 'launchpad-build-abc' "$WORK/out")" = "2" ] || fail "a resource found twice must be listed once"
grep -q 'nat-gone' "$WORK/out" && fail "deleted NAT gateway reported"
grep -q 'gone-svc' "$WORK/out" && fail "inactive ECS service reported"
grep -q 'scheduled for deletion.*k-pending' "$WORK/out" || fail "pending-deletion KMS key not shown as scheduled"
grep -q 'COSTS MONEY.*log-group:/ecs/app ~\$0.001/day' "$WORK/out" || fail "leftover log group (stored logs cost money) not listed"
grep -q 'eu-central-1(denied by an SCP)' "$WORK/out" || fail "SCP-denied region not reported as skipped"
grep -q 'expected, free.*LaunchpadDeploymentRole' "$WORK/out" || fail "deployment role not shown as expected"
grep -q 'RESULT: 8 billable resource(s) still exist, about \$1.573/day, plus 1 whose cost depends on size' "$WORK/out" || fail "summary count or total wrong"
grep -q 'expected, free.*oidc-provider/launchpad1.example.com' "$WORK/out" || fail "keyless OIDC provider (named launchpad) not listed"
grep -q 'expected, free.*oidc-provider/18-218-113-216.sslip.io' "$WORK/out" || fail "the OIDC provider the deployment role trusts not listed"
grep -q 'expected, free.*oidc-provider/lp-tagged.example.net' "$WORK/out" || fail "the OIDC provider tagged launchpad:managed-by not listed"
grep -q 'token.actions.githubusercontent.com' "$WORK/out" && fail "the customer's own OIDC provider must not be listed"
grep -q 'COSTS MONEY.*application task logs.*/ecs/hello-aws-615897c7-task ~\$0.001/day' "$WORK/out" || fail "application task log group not found by its name pattern"
grep -q 'remove: aws logs delete-log-group --region us-west-2 --log-group-name /ecs/hello-aws-615897c7-task' "$WORK/out" || fail "no removal command for the app log group"
grep -q 'customer-own-logs' "$WORK/out" && fail "a log group outside the task naming pattern must not be listed"
grep -q 'left over, free.*ECS cluster.*cluster/infra-abc-123-cluster' "$WORK/out" || fail "empty ECS cluster found by name not listed"
grep -q 'remove: aws ecs delete-cluster --region us-west-2 --cluster infra-abc-123-cluster' "$WORK/out" || fail "no removal command for the ECS cluster"
grep -q 'route53' "$FAKE_LOG" && fail "DNS checked without --hostnames"
READ_ONLY='^(sts get-caller-identity|ec2 describe-|resourcegroupstaggingapi get-resources|ecs describe-|ecs list-|kms describe-|secretsmanager describe-|rds describe-|codebuild list-|logs describe-|dynamodb describe-|route53 list-|iam get-|iam list-|s3api list-|ce get-)'
if grep -Eiv "$READ_ONLY" "$FAKE_LOG"; then
  fail "a non-read-only AWS call was made"
fi
echo "ok - leftovers reported, deleted ones skipped, read-only"

: > "$FAKE_LOG"
FAKE_CLEAN=1 bash "$SCRIPT" --regions us-west-2 > "$WORK/out" 2>&1 || fail "clean account should exit 0"
grep -q 'RESULT: nothing billable left' "$WORK/out" || grep -q 'RESULT: nothing Launchpad-tagged' "$WORK/out" || fail "clean summary missing"
grep -q -- '--region us-east-1' "$FAKE_LOG" || fail "us-east-1 (CloudFront, ACM) not scanned when left out of --regions"
echo "ok - clean account exits 0 and still scans us-east-1"

: > "$FAKE_LOG"
FAKE_CLEAN=1 bash "$SCRIPT" --regions us-west-2 --infra-id abc-123 > "$WORK/out" 2>&1 || fail "infra-scoped run failed"
grep -q 'Key=launchpad:infra,Values=abc-123' "$FAKE_LOG" || fail "--infra-id did not scope the tag filter"
FAKE_CLEAN=1 bash "$SCRIPT" --regions us-west-2 --infra-id 11111111-2222-3333-4444-555555555555 > "$WORK/out" 2>&1 || fail "infra-scoped run failed"
grep -q -- "--log-group-name-prefix /aws/eks/infra-11111111-c6426b96" "$FAKE_LOG" || fail "environment name differs from api/common/naming.py"
echo "ok - --infra-id scopes the tag filter"

: > "$FAKE_LOG"
set +e
FAKE_CLEAN=1 bash "$SCRIPT" --regions us-west-2,eu-central-1 > "$WORK/out" 2>&1
rc=$?
set -e
[ "$rc" = "3" ] || fail "a region that could not be checked must exit 3, got $rc"
grep -q 'RESULT: incomplete' "$WORK/out" || fail "incomplete result not reported"
echo "ok - an unchecked region makes the result incomplete (exit 3), never clean"

: > "$FAKE_LOG"
set +e
FAKE_CLEAN=1 bash "$SCRIPT" --regions us-west-2 --hostnames app.example.com,other.org --format json > "$WORK/out" 2>&1
rc=$?
set -e
[ "$rc" = "0" ] || fail "dangling DNS records are free and must not fail the check, got $rc"
python3 - "$WORK/out" <<'PY' || fail "JSON report invalid"
import json, sys
report = json.load(open(sys.argv[1]))
assert report["checker"] == "customer_script" and report["ok"] is True and report["result"] == "clean", report
assert report["checked_scopes"] == ["us-west-2", "us-east-1"], report["checked_scopes"]
dns = [l for l in report["leftovers"] if l["kind"] == "route53:record"]
assert {l["id"] for l in dns} == {"Z123/app.example.com.", "Z123/_abc.app.example.com."}, dns
assert all(l["status"] == "present" and l["class"] == "dangling" and l["billable"] is False for l in dns)
table = [l for l in report["leftovers"] if l["kind"] == "dynamodb:table"][0]
assert table["status"] == "retained" and table["usd_per_day"] == 0
PY
if grep -Eiv "$READ_ONLY" "$FAKE_LOG"; then fail "a non-read-only AWS call was made (json run)"; fi
echo "ok - JSON report, DNS records we wrote listed as dangling, still read-only"

: > "$FAKE_LOG"
set +e
bash "$SCRIPT" --regions us-west-2 --format json > "$WORK/out" 2>&1
rc=$?
set -e
[ "$rc" = "2" ] || fail "json mode must keep exit 2 for billable leftovers, got $rc"
python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["ok"] is False and r["usd_per_day_total"] == 1.573 and r["unpriced_billable"] == 1, r' "$WORK/out" \
  || fail "json totals wrong"
echo "ok - JSON report carries the per-day total and exit 2"
