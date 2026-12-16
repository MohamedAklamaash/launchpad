#!/bin/bash
# The account preflight in create_aws_role.sh against a stubbed AWS CLI: an SCP-denied
# region fails before any IAM change and names the regions that work, sure quota
# shortfalls fail, unreadable checks are skipped, refresh runs only warn, and
# LAUNCHPAD_SKIP_PREFLIGHT / LAUNCHPAD_PREFLIGHT_ONLY behave.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/../create_aws_role.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin"

cat > "$WORK/bin/aws" <<'STUB'
#!/bin/bash
echo "$*" >> "$FAKE_LOG"
region="${AWS_REGION:-us-east-1}"
prev=""
for a in "$@"; do
  [ "$prev" = "--region" ] && region="$a"
  prev="$a"
done
scp() {
  echo "An error occurred (UnauthorizedOperation) when calling the $1 operation: You are not authorized to perform this operation. User: arn:aws:sts::111122223333:assumed-role/Admin/me is not authorized to perform: ec2:$1 with an explicit deny in a service control policy" >&2
  exit 254
}
if [ "$1 $2" = "sts get-caller-identity" ] && [ "${FAKE_STS_REGIONAL_FAIL:-0}" = 1 ] && [ "$region" != "${FAKE_STS_OK_REGION:-us-east-1}" ]; then
  echo "An error occurred (InvalidClientTokenId) when calling the GetCallerIdentity operation: The security token included in the request is invalid" >&2
  exit 254
fi
case "$*" in *--page-size*--max-items*|*--max-items*--page-size*)
  echo "aws: [ERROR]: An error occurred (ParamValidation): Cannot specify --no-paginate along with pagination arguments: --max-items" >&2
  exit 252 ;;
esac
case " ${FAKE_SCP_REGIONS:-} " in
  *" $region "*) [ "$1" = sts ] || scp "Call" ;;
esac
case "$1 $2" in
  "sts get-caller-identity") echo "111122223333" ;;
  "ec2 describe-regions") echo "us-east-1 us-west-2 eu-west-1 ap-south-1" ;;
  "ec2 describe-availability-zones") echo 3 ;;
  "ec2 describe-vpcs")
    case "$*" in
      *cidr*) echo "None" ;;
      *length*) echo "${FAKE_VPCS:-1}" ;;
      *) echo "{}" ;;
    esac ;;
  "ec2 describe-addresses") echo 0 ;;
  "ec2 describe-internet-gateways") echo 1 ;;
  "elbv2 describe-load-balancers") case "$*" in *length*) echo 0 ;; *) echo "{}" ;; esac ;;
  "cloudfront list-distributions") case "$*" in *Quantity*) echo 0 ;; *) echo "{}" ;; esac ;;
  "codebuild list-projects")
    [ "${FAKE_CODEBUILD_SCP:-0}" = 1 ] && scp "ListProjects"
    echo "{}" ;;
  "acm list-certificates")
    [ "${FAKE_ACM_SCP:-0}" = 1 ] && scp "ListCertificates"
    echo "{}" ;;
  "ecs list-clusters"|"ecr describe-repositories"|"logs describe-log-groups"|"kms list-keys"|\
  "secretsmanager list-secrets"|"dynamodb list-tables"|"cloudtrail describe-trails") echo "{}" ;;
  "service-quotas get-service-quota")
    [ "${FAKE_QUOTAS_DENIED:-0}" = 1 ] && { echo "AccessDeniedException" >&2; exit 254; }
    case "$*" in *L-2DC20C30*) echo "${FAKE_CODEBUILD_QUOTA:-1.0}" ;; *) echo 5 ;; esac ;;
  "service-quotas get-aws-default-service-quota")
    [ "${FAKE_QUOTAS_DENIED:-0}" = 1 ] && { echo "AccessDeniedException" >&2; exit 254; }
    echo 5 ;;
  "resourcegroupstaggingapi get-resources") echo "${FAKE_LEFTOVER:-None}" ;;
  *) echo "unexpected call: $*" >&2; exit 99 ;;
esac
STUB
chmod +x "$WORK/bin/aws"

export PATH="$WORK/bin:$PATH"
export FAKE_LOG="$WORK/calls.log"
export LAUNCHPAD_PLATFORM_ACCOUNT_ID=999988887777 LAUNCHPAD_PLATFORM_USER=launchpad-platform
unset LAUNCHPAD_INFRA_ID LAUNCHPAD_CALLBACK_URL LAUNCHPAD_ONBOARDING_TOKEN LAUNCHPAD_API_KEY LAUNCHPAD_MOCK \
  LAUNCHPAD_SKIP_PREFLIGHT LAUNCHPAD_PREFLIGHT_ONLY LAUNCHPAD_TRUST_MODE 2>/dev/null || true

OUT="$WORK/out"
fail() { echo "FAIL: $*" >&2; echo "--- output" >&2; cat "$OUT" >&2; exit 1; }
run() {
  : > "$FAKE_LOG"
  set +e
  env "$@" bash "$SCRIPT" > "$OUT" 2>&1
  RC=$?
  set -e
}
no_iam() { if grep -q '^iam ' "$FAKE_LOG"; then fail "an IAM call was made: $(grep '^iam ' "$FAKE_LOG" | head -1)"; fi; }

# 1. SCP denies the deployment region: fail before any IAM change, list the regions that work.
run LAUNCHPAD_REGION=us-east-1 FAKE_SCP_REGIONS="us-east-1 eu-west-1"
[ "$RC" = 1 ] || fail "SCP-denied region: expected exit 1, got $RC"
grep -q 'Region us-east-1 is denied by a service control policy' "$OUT" || fail "no SCP explanation"
grep -q 'Regions that work for this account: us-west-2 ap-south-1' "$OUT" || fail "allowed regions not listed"
grep -q 'create a new infrastructure in one of those regions' "$OUT" || fail "no region workaround"
grep -q 'Nothing was changed in your account' "$OUT" || fail "no nothing-changed line"
no_iam
echo "ok - SCP-denied region fails early with the allowed-region workaround"

# 2. A clean account passes; PREFLIGHT_ONLY stops before IAM.
run LAUNCHPAD_REGION=us-west-2 LAUNCHPAD_PREFLIGHT_ONLY=1
[ "$RC" = 0 ] || fail "clean account: expected exit 0, got $RC"
grep -q 'Account preflight v2, region us-west-2' "$OUT" || fail "preflight header missing"
grep -q 'Preflight v2: 0 failed' "$OUT" || fail "clean account reported failures"
grep -q 'Estimated cost while running: about' "$OUT" || fail "no cost estimate line"
grep -q 'Deploy region:    us-west-2' "$OUT" || fail "banner does not show the deploy region"
no_iam
echo "ok - clean account passes, cost line printed, PREFLIGHT_ONLY changes nothing"

grep -q 'Load balancers (ELB)' "$OUT" && ! grep -q 'WARN\] Load balancers' "$OUT" || fail "ELB probe is not a clean PASS (real CLI rejects --page-size with --max-items)"
grep -q 'Audit trail' "$OUT" && fail "CloudTrail probe is back, but ECS infrastructures never create a trail"
echo "ok - every probe passes the CLI's own argument validation"

# 2b. A region whose regional STS endpoint fails (not enabled) still reaches the region check.
run LAUNCHPAD_REGION=ap-east-1 FAKE_STS_REGIONAL_FAIL=1 FAKE_SCP_REGIONS="ap-east-1"
[ "$RC" = 1 ] || fail "regional STS failure: expected exit 1, got $RC"
grep -q 'probably not logged in' "$OUT" && fail "a regional STS failure was reported as a login problem"
grep -q 'Region ap-east-1 is denied' "$OUT" || fail "regional STS failure did not reach the region check"
echo "ok - a failing regional STS endpoint falls back to us-east-1"

# 2c. The owner's case: an SCP denies us-east-1 (STS included); CloudShell's own region works.
run AWS_REGION=eu-west-1 LAUNCHPAD_REGION=us-east-1 FAKE_STS_REGIONAL_FAIL=1 FAKE_STS_OK_REGION=eu-west-1 FAKE_SCP_REGIONS="us-east-1"
[ "$RC" = 1 ] || fail "us-east-1 denied: expected exit 1, got $RC"
grep -q 'probably not logged in' "$OUT" && fail "STS fallback ignored CloudShell's own region"
grep -q 'Region us-east-1 is denied' "$OUT" || fail "us-east-1 denial did not reach the region check"
echo "ok - STS falls back to CloudShell's own region when us-east-1 is denied"

# 3. CodeBuild concurrency 0 (new accounts) fails.
run LAUNCHPAD_REGION=us-west-2 FAKE_CODEBUILD_QUOTA=0.0
[ "$RC" = 1 ] || fail "CodeBuild quota 0: expected exit 1, got $RC"
grep -q 'CodeBuild concurrent builds (Linux/Medium): quota is 0' "$OUT" || fail "CodeBuild quota FAIL missing"
no_iam
echo "ok - CodeBuild quota of 0 fails"

# 4. VPCs at the limit fail; SKIP_PREFLIGHT bypasses the preflight entirely.
run LAUNCHPAD_REGION=us-west-2 FAKE_VPCS=5 LAUNCHPAD_PREFLIGHT_ONLY=1
[ "$RC" = 1 ] || fail "VPC limit: expected exit 1, got $RC"
grep -q 'VPCs: 5 of 5 in use, Launchpad needs 1 more' "$OUT" || fail "VPC quota FAIL missing"
run LAUNCHPAD_REGION=us-west-2 FAKE_VPCS=5 LAUNCHPAD_SKIP_PREFLIGHT=1 LAUNCHPAD_PREFLIGHT_ONLY=1
[ "$RC" = 0 ] || fail "SKIP_PREFLIGHT: expected exit 0, got $RC"
grep -q 'Account preflight skipped (LAUNCHPAD_SKIP_PREFLIGHT=1)' "$OUT" || fail "skip line missing"
if grep -q 'service-quotas' "$FAKE_LOG"; then fail "SKIP_PREFLIGHT still ran quota checks"; fi
echo "ok - VPC quota shortfall fails; LAUNCHPAD_SKIP_PREFLIGHT=1 skips"

# 5. A refresh run (script API key) on a working infra: quotas and leftovers are not
#    checked (its own VPC counts) and a service denial only warns.
run LAUNCHPAD_REGION=us-west-2 FAKE_VPCS=5 FAKE_CODEBUILD_SCP=1 LAUNCHPAD_PREFLIGHT_ONLY=1 \
  LAUNCHPAD_INFRA_ID=11111111-2222-3333-4444-555555555555 LAUNCHPAD_CALLBACK_URL=https://lp.example/cb LAUNCHPAD_API_KEY=k
[ "$RC" = 0 ] || fail "refresh run: expected exit 0, got $RC"
grep -q '\[WARN\] Image builds (CodeBuild): denied by an organization SCP' "$OUT" || fail "refresh: SCP denial not downgraded to WARN"
if grep -q 'service-quotas' "$FAKE_LOG"; then fail "refresh run checked quotas"; fi
echo "ok - refresh runs only warn and skip quota checks"

# 6. A needed service denied by an SCP fails; an optional one (ACM us-east-1) only warns.
run LAUNCHPAD_REGION=us-west-2 FAKE_CODEBUILD_SCP=1 FAKE_ACM_SCP=1
[ "$RC" = 1 ] || fail "CodeBuild SCP: expected exit 1, got $RC"
grep -q '\[FAIL\] Image builds (CodeBuild): denied by an organization SCP' "$OUT" || fail "CodeBuild SCP FAIL missing"
grep -q '\[WARN\] Custom-domain certificates (ACM in us-east-1): denied' "$OUT" || fail "ACM SCP should only warn"
grep -q 'Preflight v2: 1 failed' "$OUT" || fail "ACM denial counted as a failure"
echo "ok - needed service denied fails, optional one warns"

# 7. Unreadable quotas are skipped, not failed; leftovers from another infra warn.
run LAUNCHPAD_REGION=us-west-2 FAKE_QUOTAS_DENIED=1 FAKE_LEFTOVER="aaaaaaaa-old-infra" LAUNCHPAD_PREFLIGHT_ONLY=1
[ "$RC" = 0 ] || fail "unreadable quotas: expected exit 0, got $RC"
grep -q '\[SKIP\] VPCs quota: not readable' "$OUT" || fail "unreadable quota not skipped"
grep -q '\[WARN\] Resources from other Launchpad infrastructure(s) are still in us-west-2: aaaaaaaa-old-infra' "$OUT" || fail "leftover warning missing"
echo "ok - unreadable quotas skip, leftovers warn"

# 8. No LAUNCHPAD_REGION (an old dashboard command): skipped, never probes a guessed region.
run LAUNCHPAD_PREFLIGHT_ONLY=1
[ "$RC" = 0 ] || fail "no region: expected exit 0, got $RC"
grep -q 'Account preflight skipped: LAUNCHPAD_REGION is not set' "$OUT" || fail "no-region skip line missing"
if grep -q 'describe-availability-zones' "$FAKE_LOG"; then fail "probed a region without LAUNCHPAD_REGION"; fi
echo "ok - unset region skips the preflight"

# 9. A malformed region is refused before any AWS call.
run LAUNCHPAD_REGION='us-west-2;rm -rf /'
[ "$RC" = 1 ] || fail "bad region: expected exit 1, got $RC"
grep -q 'is not an AWS region name' "$OUT" || fail "bad region message missing"
[ ! -s "$FAKE_LOG" ] || fail "AWS was called with a malformed region"
echo "ok - malformed region refused"

# 10. Mock runs never preflight.
run LAUNCHPAD_REGION=us-west-2 LAUNCHPAD_MOCK=1 LAUNCHPAD_ACCOUNT_ID=111122223333 LAUNCHPAD_PREFLIGHT_ONLY=1
[ "$RC" = 0 ] || fail "mock: expected exit 0, got $RC"
[ ! -s "$FAKE_LOG" ] || fail "mock run called AWS"
echo "ok - mock runs skip the preflight"

echo "All preflight assertions passed."
