#!/bin/bash
# verify_cleanup.sh against a stubbed AWS CLI: it must report billable leftovers (exit 2),
# skip resources the tagging API still lists after deletion, treat KMS keys pending
# deletion as gone, survive an SCP-denied region, and make no mutating call.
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
          "arn:aws:logs:us-west-2:111122223333:log-group:/ecs/app" ;;
      eu-central-1)
        echo "An error occurred (AccessDeniedException) when calling the GetResources operation: User is not authorized with an explicit deny in a service control policy" >&2
        exit 254 ;;
      *) echo "None" ;;
    esac ;;
  "ec2 describe-nat-gateways")
    case "$*" in *nat-live*) echo "available" ;; *) echo "deleted" ;; esac ;;
  "ecs describe-services") echo "INACTIVE" ;;
  "kms describe-key") echo "PendingDeletion" ;;
  "iam get-role") echo "LaunchpadDeploymentRole" ;;
  "iam list-roles") echo "None" ;;
  "iam list-open-id-connect-providers") echo "arn:aws:iam::111122223333:oidc-provider/launchpad1.example.com" ;;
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
grep -q 'COSTS MONEY.*nat-live' "$WORK/out" || fail "live NAT gateway not reported as billable"
grep -q 'nat-gone' "$WORK/out" && fail "deleted NAT gateway reported"
grep -q 'gone-svc' "$WORK/out" && fail "inactive ECS service reported"
grep -q 'scheduled for deletion.*k-pending' "$WORK/out" || fail "pending-deletion KMS key not shown as scheduled"
grep -q 'left over.*log-group' "$WORK/out" || fail "free leftover log group not listed"
grep -q 'eu-central-1(denied by an SCP)' "$WORK/out" || fail "SCP-denied region not reported as skipped"
grep -q 'expected, free.*LaunchpadDeploymentRole' "$WORK/out" || fail "deployment role not shown as expected"
grep -q 'RESULT: 1 billable' "$WORK/out" || fail "summary count wrong"
grep -q 'left over, free.*oidc-provider/launchpad1.example.com' "$WORK/out" || fail "keyless OIDC provider not listed"
if grep -Eiv '^(sts get-caller-identity|ec2 describe-|resourcegroupstaggingapi get-resources|ecs describe-|kms describe-|iam get-|iam list-|s3api list-|ce get-)' "$FAKE_LOG"; then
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
echo "ok - --infra-id scopes the tag filter"

: > "$FAKE_LOG"
set +e
FAKE_CLEAN=1 bash "$SCRIPT" --regions us-west-2,eu-central-1 > "$WORK/out" 2>&1
rc=$?
set -e
[ "$rc" = "3" ] || fail "a region that could not be checked must exit 3, got $rc"
grep -q 'RESULT: incomplete' "$WORK/out" || fail "incomplete result not reported"
echo "ok - an unchecked region makes the result incomplete (exit 3), never clean"
