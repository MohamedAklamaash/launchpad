#!/bin/bash
# Exercises create_aws_role.sh's trust-policy / compute-type merge logic against a
# stubbed `aws` CLI (fake_aws.sh) instead of a real AWS account.
#
# Covers:
#   1. single ExternalId -> list merge when a second infra onboards onto the same role
#   2. dedupe: re-running for the same infra never duplicates its own id
#   3. compute-type union: an eks run after an ecs_fargate run installs the eks policy
#      document and never downgrades a later ecs_fargate-only run back off it
#   4. cross-path exclusivity (F8): the script refuses outright against a role tagged
#      launchpad:managed-by=cloudformation, without touching the trust policy
#   5. onboarding UX: wrong-account abort before any IAM write, callback outcome
#      (banner only on success, specific guidance, non-zero exit), pre-flight checks,
#      loud AccessDenied, foreign-trust warning, truncated download, and
#      delete_aws_role.sh (ordering, idempotence, refusals)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CREATE_ROLE_SH="$REPO_ROOT/app_scripts/create_aws_role.sh"

FAILURES=0

# Fake platform principal for the whole file. create_aws_role.sh now requires these to
# be set explicitly (no hardcoded default) outside LAUNCHPAD_MOCK=1.
PLATFORM_ACCOUNT_ID="210987654321"
PLATFORM_USER="launchpad-platform"

pass() { echo "ok - $1"; }
fail() { echo "FAIL - $1"; FAILURES=$((FAILURES + 1)); }

assert_contains() {
  local haystack="$1" needle="$2" desc="$3"
  case "$haystack" in
    *"$needle"*) pass "$desc" ;;
    *) fail "$desc (expected to find: $needle)"; echo "--- actual ---"; echo "$haystack"; echo "--------------" ;;
  esac
}

assert_not_contains() {
  local haystack="$1" needle="$2" desc="$3"
  case "$haystack" in
    *"$needle"*) fail "$desc (did not expect to find: $needle)"; echo "--- actual ---"; echo "$haystack"; echo "--------------" ;;
    *) pass "$desc" ;;
  esac
}

run_create_role() {
  # Runs create_aws_role.sh against the stubbed aws, with LAUNCHPAD_MOCK unset so it
  # actually exercises the AWS-call path via fake_aws.sh. No LAUNCHPAD_INFRA_ID /
  # LAUNCHPAD_CALLBACK_URL is set, so the script skips the network callback entirely.
  (
    PATH="$TMP_BIN:$PATH"
    FAKE_AWS_STATE="$STATE_DIR"
    LAUNCHPAD_EXTERNAL_ID="$1"
    LAUNCHPAD_COMPUTE_TYPE="$2"
    LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID"
    LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER"
    export PATH FAKE_AWS_STATE LAUNCHPAD_EXTERNAL_ID LAUNCHPAD_COMPUTE_TYPE
    export LAUNCHPAD_PLATFORM_ACCOUNT_ID LAUNCHPAD_PLATFORM_USER
    bash "$CREATE_ROLE_SH"
  ) >"$STATE_DIR/last-run.log" 2>&1
}

setup() {
  TMP_ROOT=$(mktemp -d)
  TMP_BIN="$TMP_ROOT/bin"
  STATE_DIR="$TMP_ROOT/state"
  mkdir -p "$TMP_BIN" "$STATE_DIR"
  cp "$SCRIPT_DIR/fake_aws.sh" "$TMP_BIN/aws"
  cp "$SCRIPT_DIR/fake_curl.sh" "$TMP_BIN/curl"
  chmod +x "$TMP_BIN/aws" "$TMP_BIN/curl"
}

teardown() {
  rm -rf "$TMP_ROOT"
}

# ── Test 1: single -> list merge, and principal/action stay exactly right ──────────

test_single_to_list_merge() {
  setup
  run_create_role "infra-aaaa" "ecs_fargate"
  run_create_role "infra-bbbb" "ecs_fargate"

  local trust
  trust=$(cat "$STATE_DIR/last-applied-trust-policy.json")

  assert_contains "$trust" '"infra-aaaa"' "second run keeps the first infra's ExternalId"
  assert_contains "$trust" '"infra-bbbb"' "second run adds the new infra's ExternalId"
  assert_contains "$trust" '"sts:AssumeRole"' "action is still exactly sts:AssumeRole"
  assert_contains "$trust" "$PLATFORM_USER" "principal is still the platform user"

  python3 - "$STATE_DIR/last-applied-trust-policy.json" <<'PYEOF'
import json, sys
doc = json.load(open(sys.argv[1]))
ext_id = doc["Statement"][0]["Condition"]["StringEquals"]["sts:ExternalId"]
assert isinstance(ext_id, list), f"expected a list, got {ext_id!r}"
assert sorted(ext_id) == ["infra-aaaa", "infra-bbbb"], ext_id
print("ok - ExternalId condition is a two-element list, no duplicates")
PYEOF

  teardown
}

# ── Test 2: re-running for the same infra does not duplicate its own id ────────────

test_dedupe_same_infra() {
  setup
  run_create_role "infra-aaaa" "ecs_fargate"
  run_create_role "infra-aaaa" "ecs_fargate"

  python3 - "$STATE_DIR/last-applied-trust-policy.json" <<'PYEOF'
import json, sys
doc = json.load(open(sys.argv[1]))
ext_id = doc["Statement"][0]["Condition"]["StringEquals"]["sts:ExternalId"]
ids = ext_id if isinstance(ext_id, list) else [ext_id]
assert ids == ["infra-aaaa"], f"expected no duplicate, got {ids!r}"
print("ok - re-running for the same infra does not duplicate its ExternalId")
PYEOF

  teardown
}

# ── Test 3: compute-type union, and never-downgrade ────────────────────────────────

test_compute_type_union_never_downgrades() {
  setup
  run_create_role "infra-aaaa" "ecs_fargate"
  local policy_after_ecs
  policy_after_ecs=$(cat "$STATE_DIR/last-applied-policy-document.json")
  assert_not_contains "$policy_after_ecs" "eks:CreateCluster" "ecs_fargate-only role does not get EKS actions"

  run_create_role "infra-bbbb" "eks"
  local role_after_eks policy_after_eks
  role_after_eks=$(cat "$STATE_DIR/role.json")
  policy_after_eks=$(cat "$STATE_DIR/last-applied-policy-document.json")
  assert_contains "$policy_after_eks" "eks:CreateCluster" "adding an eks infra installs the eks policy document"
  assert_contains "$role_after_eks" '"MaxSessionDuration": 7200' "adding an eks infra raises max session duration to 2h"
  assert_contains "$role_after_eks" "ecs_fargate+eks" "compute-types tag records the union (+ separated: IAM tag values reject commas)"

  run_create_role "infra-aaaa" "ecs_fargate"
  local role_after_refresh policy_after_refresh
  role_after_refresh=$(cat "$STATE_DIR/role.json")
  policy_after_refresh=$(cat "$STATE_DIR/last-applied-policy-document.json")
  assert_contains "$policy_after_refresh" "eks:CreateCluster" "refreshing the ecs_fargate infra does not downgrade the shared role's policy"
  assert_contains "$role_after_refresh" '"MaxSessionDuration": 7200' "refreshing the ecs_fargate infra does not lower max session duration back down"

  teardown
}

# ── Test 4: a legacy, untagged role that already serves EKS ────────────────────────
# (created by a script version from before the launchpad:compute-types tag existed)
# must not be downgraded just because the tag is missing. The script infers this two
# independent ways (an "eks:" action in the live policy document, OR a 2h max session)
# — each seed below isolates one signal by deliberately leaving the other one absent,
# so a regression that breaks just one detection path still fails a test.

_seed_legacy_role() {
  # $1: MaxSessionDuration to seed. $2: "with_eks_actions" or "ecs_only" for the seeded
  # policy document.
  cat > "$STATE_DIR/role.json" <<JSON
{
  "Role": {
    "AssumeRolePolicyDocument": {
      "Version": "2012-10-17",
      "Statement": [
        {
          "Effect": "Allow",
          "Principal": {"AWS": "arn:aws:iam::${PLATFORM_ACCOUNT_ID}:user/${PLATFORM_USER}"},
          "Action": "sts:AssumeRole",
          "Condition": {"StringEquals": {"sts:ExternalId": "infra-legacy"}}
        }
      ]
    },
    "MaxSessionDuration": $1,
    "Tags": []
  }
}
JSON
  echo '{"DefaultVersionId": "v1"}' > "$STATE_DIR/policy.json"
  if [ "$2" = "with_eks_actions" ]; then
    cat > "$STATE_DIR/policy-document.json" <<'JSON'
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["ec2:*", "ecs:*"], "Resource": "*"},
    {"Effect": "Allow", "Action": ["eks:CreateCluster", "eks:List*", "eks:Describe*"], "Resource": "*"}
  ]
}
JSON
  else
    cat > "$STATE_DIR/policy-document.json" <<'JSON'
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["ec2:*", "ecs:*"], "Resource": "*"}
  ]
}
JSON
  fi
}

test_legacy_role_detected_via_policy_document_alone() {
  # MaxSessionDuration is left at the ecs_fargate default (3600): if detection relied
  # on the max-session signal, this would wrongly look like an ecs_fargate-only role.
  # Only the policy document's own "eks:" actions can catch it here.
  setup
  _seed_legacy_role 3600 with_eks_actions

  run_create_role "infra-new" "ecs_fargate"

  local trust role policy
  trust=$(cat "$STATE_DIR/last-applied-trust-policy.json")
  role=$(cat "$STATE_DIR/role.json")
  policy=$(cat "$STATE_DIR/last-applied-policy-document.json")

  assert_contains "$trust" '"infra-legacy"' "legacy infra's ExternalId survives an untagged legacy role's first post-fix run"
  assert_contains "$trust" '"infra-new"' "new infra's ExternalId is added alongside the legacy one"
  assert_contains "$policy" "eks:CreateCluster" "an untagged legacy role's already-installed EKS grant (detected from the policy document) is not stripped by an ecs_fargate-only run"
  assert_contains "$role" '"MaxSessionDuration": 7200' "detecting EKS from the policy document alone still raises max session duration to 2h"
  assert_contains "$role" "eks" "the compute-types tag is backfilled with the inferred eks type"

  teardown
}

test_legacy_role_detected_via_max_session_alone() {
  # The policy document has no "eks:" action at all: if detection relied on the
  # document, this would wrongly look like an ecs_fargate-only role. Only the existing
  # 2h max session duration can catch it here.
  setup
  _seed_legacy_role 7200 ecs_only

  run_create_role "infra-new" "ecs_fargate"

  local policy role
  policy=$(cat "$STATE_DIR/last-applied-policy-document.json")
  role=$(cat "$STATE_DIR/role.json")

  assert_contains "$policy" "eks:CreateCluster" "detecting EKS from a 2h max session alone still installs the eks policy document"
  assert_contains "$role" '"MaxSessionDuration": 7200' "the pre-existing 2h max session is preserved, not lowered back to the ecs_fargate default"
  assert_contains "$role" "eks" "the compute-types tag is backfilled with the inferred eks type"

  teardown
}

# ── Test 5: LAUNCHPAD_PLATFORM_ACCOUNT_ID / _USER have no hardcoded default ────────
# A stale hardcoded default here previously built a trust policy naming the wrong AWS
# principal, which IAM rejects with "MalformedPolicyDocument: Invalid principal". See
# app_scripts/create_aws_role.sh. Outside LAUNCHPAD_MOCK=1 both must be required.

test_missing_platform_account_id_fails_outside_mock() {
  setup
  set +e
  (
    PATH="$TMP_BIN:$PATH"
    FAKE_AWS_STATE="$STATE_DIR"
    LAUNCHPAD_EXTERNAL_ID="infra-aaaa"
    LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER"
    unset LAUNCHPAD_PLATFORM_ACCOUNT_ID
    export PATH FAKE_AWS_STATE LAUNCHPAD_EXTERNAL_ID LAUNCHPAD_PLATFORM_USER
    bash "$CREATE_ROLE_SH"
  ) >"$STATE_DIR/last-run.log" 2>&1
  local exit_code=$?
  set -e

  [ "$exit_code" -ne 0 ] && pass "missing LAUNCHPAD_PLATFORM_ACCOUNT_ID exits non-zero" \
    || fail "missing LAUNCHPAD_PLATFORM_ACCOUNT_ID should have exited non-zero"
  assert_contains "$(cat "$STATE_DIR/last-run.log")" "LAUNCHPAD_PLATFORM_ACCOUNT_ID is required" \
    "error message names the missing variable"

  teardown
}

test_missing_platform_user_fails_outside_mock() {
  setup
  set +e
  (
    PATH="$TMP_BIN:$PATH"
    FAKE_AWS_STATE="$STATE_DIR"
    LAUNCHPAD_EXTERNAL_ID="infra-aaaa"
    LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID"
    unset LAUNCHPAD_PLATFORM_USER
    export PATH FAKE_AWS_STATE LAUNCHPAD_EXTERNAL_ID LAUNCHPAD_PLATFORM_ACCOUNT_ID
    bash "$CREATE_ROLE_SH"
  ) >"$STATE_DIR/last-run.log" 2>&1
  local exit_code=$?
  set -e

  [ "$exit_code" -ne 0 ] && pass "missing LAUNCHPAD_PLATFORM_USER exits non-zero" \
    || fail "missing LAUNCHPAD_PLATFORM_USER should have exited non-zero"
  assert_contains "$(cat "$STATE_DIR/last-run.log")" "LAUNCHPAD_PLATFORM_USER is required" \
    "error message names the missing variable"

  teardown
}

# ── Test 6: cross-path exclusivity — refuse a CloudFormation-managed role ──────────
# (F8 ticket 2) create_aws_role.sh must never write to a role a CFN stack owns.

_seed_cfn_managed_role() {
  cat > "$STATE_DIR/role.json" <<JSON
{
  "Role": {
    "AssumeRolePolicyDocument": {
      "Version": "2012-10-17",
      "Statement": [
        {
          "Effect": "Allow",
          "Principal": {"AWS": "arn:aws:iam::${PLATFORM_ACCOUNT_ID}:user/${PLATFORM_USER}"},
          "Action": "sts:AssumeRole",
          "Condition": {"StringEquals": {"sts:ExternalId": ["infra-cfn"]}}
        }
      ]
    },
    "MaxSessionDuration": 3600,
    "Tags": [{"Key": "launchpad:managed-by", "Value": "cloudformation"}]
  }
}
JSON
}

test_refuses_cloudformation_managed_role() {
  setup
  _seed_cfn_managed_role

  set +e
  run_create_role "infra-new" "ecs_fargate"
  local exit_code=$?
  set -e
  local log
  log=$(cat "$STATE_DIR/last-run.log")

  [ "$exit_code" -ne 0 ] && pass "refuses to run against a launchpad:managed-by=cloudformation role" \
    || { fail "should have refused against a CloudFormation-managed role"; echo "$log"; }
  assert_contains "$log" "managed by a CloudFormation stack" "error message explains why it refused"
  [ ! -f "$STATE_DIR/last-applied-trust-policy.json" ] && \
    pass "never wrote a trust policy against the CloudFormation-managed role" \
    || fail "should not have written a trust policy against the CloudFormation-managed role"

  teardown
}

test_mock_mode_falls_back_to_dev_placeholder_principal() {
  # Mirrors core/settings.py's own MODE=dev placeholder
  # (arn:aws:iam::000000000000:user/dev-placeholder) so mock mode stays self-consistent
  # without requiring the platform vars.
  setup
  set +e
  (
    LAUNCHPAD_MOCK=1
    LAUNCHPAD_ACCOUNT_ID="123456789012"
    LAUNCHPAD_EXTERNAL_ID="infra-mock"
    unset LAUNCHPAD_PLATFORM_ACCOUNT_ID LAUNCHPAD_PLATFORM_USER
    export LAUNCHPAD_MOCK LAUNCHPAD_ACCOUNT_ID LAUNCHPAD_EXTERNAL_ID
    bash "$CREATE_ROLE_SH"
  ) >"$STATE_DIR/last-run.log" 2>&1
  local exit_code=$?
  set -e
  local log
  log=$(cat "$STATE_DIR/last-run.log")

  [ "$exit_code" -eq 0 ] && pass "mock mode succeeds without the platform vars" \
    || { fail "mock mode should not require the platform vars"; echo "$log"; }
  assert_contains "$log" "Platform account: 000000000000" "mock mode defaults to the dev-placeholder account"
  assert_contains "$log" "Platform user:    dev-placeholder" "mock mode defaults to the dev-placeholder user"

  teardown
}

# ── Onboarding UX scenarios ────────────────────────────────────────────────────────
# What the customer sees: fail before mutating, say what is wrong, never claim success
# after a failed callback, and undo cleanly.

BASH_BIN=$(command -v bash)
DELETE_ROLE_SH="$REPO_ROOT/app_scripts/delete_aws_role.sh"
CALLBACK_URL="https://launchpad.example/api/infrastructures/onboarding/callback"

# Runs a script (arg 1) with the stub aws/curl first on PATH. Remaining args are
# KEY=VALUE env assignments. Sets LAST_EXIT and LAST_LOG.
run_script() {
  local script="$1"
  shift
  set +e
  env PATH="$TMP_BIN:$PATH" FAKE_AWS_STATE="$STATE_DIR" FAKE_CURL_LOG="$STATE_DIR/curl.log" \
    "$@" "$BASH_BIN" "$script" >"$STATE_DIR/last-run.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG=$(cat "$STATE_DIR/last-run.log")
}

run_dashboard_command() {
  run_script "$CREATE_ROLE_SH" \
    LAUNCHPAD_INFRA_ID=infra-aaaa LAUNCHPAD_EXTERNAL_ID=infra-aaaa \
    LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_ONBOARDING_TOKEN=tok123 \
    LAUNCHPAD_COMPUTE_TYPE=ecs_fargate \
    LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID" LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER" \
    "$@"
}

assert_exit_nonzero() {
  [ "$LAST_EXIT" -ne 0 ] && pass "$1" || { fail "$1 (exited 0)"; echo "$LAST_LOG"; }
}

assert_exit_zero() {
  [ "$LAST_EXIT" -eq 0 ] && pass "$1" || { fail "$1 (exit $LAST_EXIT)"; echo "$LAST_LOG"; }
}

assert_no_iam_calls() {
  if [ ! -f "$STATE_DIR/calls.log" ] || ! grep -q '^iam\.' "$STATE_DIR/calls.log"; then
    pass "$1"
  else
    fail "$1"; cat "$STATE_DIR/calls.log"
  fi
}

assert_no_call() {
  if [ ! -f "$STATE_DIR/calls.log" ] || ! grep -qx "$1" "$STATE_DIR/calls.log"; then
    pass "never called $1"
  else
    fail "should never have called $1"; cat "$STATE_DIR/calls.log"
  fi
}

# ── wrong account: abort before any IAM write ──

test_wrong_account_aborts_before_any_iam_call() {
  setup
  run_dashboard_command FAKE_AWS_ACCOUNT_ID=111111111111 LAUNCHPAD_EXPECTED_ACCOUNT_ID=222222222222

  assert_exit_nonzero "signed in to the wrong account exits non-zero"
  assert_contains "$LAST_LOG" "signed in to AWS account 111111111111" "names the account you are signed in to"
  assert_contains "$LAST_LOG" "created for account 222222222222" "names the account the infrastructure was created for"
  assert_no_iam_calls "no IAM call is made before the account check"
  [ ! -f "$STATE_DIR/curl.log" ] && pass "no callback is sent" || fail "callback must not be sent"
  teardown
}

test_matching_expected_account_proceeds_and_banner_shows_it() {
  setup
  run_dashboard_command FAKE_AWS_ACCOUNT_ID=111111111111 LAUNCHPAD_EXPECTED_ACCOUNT_ID=111111111111

  assert_exit_zero "matching expected account succeeds"
  assert_contains "$LAST_LOG" "AWS account:      111111111111" "banner prints the account id"
  assert_contains "$LAST_LOG" "IAM is global" "banner explains the region instead of showing a misleading one"
  assert_not_contains "$LAST_LOG" "us-east-1" "banner no longer prints a region the wizard choice does not control"
  teardown
}

# ── callback outcome: banner only on success, specific guidance, non-zero exit ──

test_callback_success_prints_banner_and_next_steps() {
  setup
  run_dashboard_command FAKE_CURL_CODE=202
  assert_exit_zero "202 callback exits 0"
  assert_contains "$LAST_LOG" "Launchpad Role Setup Complete" "success banner after a successful callback"
  assert_contains "$LAST_LOG" "about 5-10 minutes" "Fargate next steps give the 5-10 minute estimate"
  assert_contains "$(cat "$STATE_DIR/curl.log")" '"account_id":"111111111111"' "callback carries the caller account id"
  teardown

  setup
  run_dashboard_command FAKE_CURL_CODE=202 LAUNCHPAD_COMPUTE_TYPE=eks
  assert_contains "$LAST_LOG" "about 15-20 minutes" "EKS next steps give the 15-20 minute estimate"
  teardown

  setup
  run_dashboard_command FAKE_CURL_CODE=202 LAUNCHPAD_MOCK=1 LAUNCHPAD_ACCOUNT_ID=111111111111
  assert_exit_zero "mock 202 callback exits 0"
  assert_contains "$LAST_LOG" "simulated in demo mode and finishes within seconds" "mock next steps say provisioning is simulated"
  case "$LAST_LOG" in *"Provisioning takes about"*) fail "mock next steps should not give a minutes estimate" ;; *) pass "mock next steps give no minutes estimate" ;; esac
  teardown
}

test_callback_token_expired_guidance_and_exit() {
  setup
  run_dashboard_command FAKE_CURL_CODE=403 \
    FAKE_CURL_BODY='{"error":"Onboarding token expired; open the infrastructure page and click Show setup command for a fresh token"}'

  assert_exit_nonzero "an expired token exits non-zero"
  assert_not_contains "$LAST_LOG" "Setup Complete" "no success banner after a failed callback"
  assert_contains "$LAST_LOG" "click Show setup command" "tells the customer to get a new command from the infrastructure page"
  [ -f "$STATE_DIR/role.json" ] && pass "IAM work stays in place so a re-run only retries the callback" \
    || fail "role should exist after the callback failed"

  run_dashboard_command FAKE_CURL_CODE=202
  assert_exit_zero "re-running the same command after a failed callback succeeds"
  assert_contains "$LAST_LOG" "Role exists; refreshing trust policy" "re-run goes through the idempotent update path"
  teardown
}

test_callback_assume_role_failed_says_how_long_to_wait() {
  setup
  run_dashboard_command FAKE_CURL_CODE=403 \
    FAKE_CURL_BODY='{"error":"AssumeRole failed","details":"ClientError","retry_after_seconds":45}'
  assert_exit_nonzero "AssumeRole failure exits non-zero"
  assert_contains "$LAST_LOG" "Wait 45 seconds, then re-run the same command" "uses retry_after_seconds from the response"
  teardown
}

test_callback_account_mismatch_names_account() {
  setup
  run_dashboard_command FAKE_CURL_CODE=403 LAUNCHPAD_EXPECTED_ACCOUNT_ID=111111111111 \
    FAKE_CURL_BODY='{"error":"Infrastructure not found or account ID does not match"}'
  assert_exit_nonzero "account mismatch from the server exits non-zero"
  assert_contains "$LAST_LOG" "AWS account 111111111111" "names the account the script ran in"
  teardown
}

test_callback_server_error_shows_body() {
  setup
  run_dashboard_command FAKE_CURL_CODE=500 FAKE_CURL_BODY='{"error":"Internal error"}'
  assert_exit_nonzero "5xx exits non-zero"
  assert_contains "$LAST_LOG" '{"error":"Internal error"}' "shows the response body"
  teardown
}

test_callback_explains_platform_aws_not_configured() {
  setup
  run_dashboard_command FAKE_CURL_CODE=503 \
    FAKE_CURL_BODY='{"error":"Platform AWS is not configured on this Launchpad deployment yet, so AWS accounts cannot be connected and apps cannot be deployed. Nothing was created in your account.","code":"platform_aws_not_configured"}'
  assert_exit_nonzero "platform not configured exits non-zero"
  assert_contains "$LAST_LOG" "Platform AWS is not configured on this Launchpad deployment yet" "shows the server's explanation"
  assert_not_contains "$LAST_LOG" "Wait a minute" "does not tell the customer to retry"
  teardown
}

test_mock_runs_report_mock_on_the_callback() {
  setup
  run_dashboard_command FAKE_CURL_CODE=202
  assert_contains "$(cat "$STATE_DIR/curl.log")" '"mock":false' "a real run reports mock:false"
  teardown
}

test_callback_connect_failure_reports_000_once() {
  setup
  run_dashboard_command FAKE_CURL_EXIT=7
  assert_exit_nonzero "unreachable Launchpad exits non-zero"
  assert_contains "$LAST_LOG" "Callback HTTP status: 000" "status is 000"
  assert_not_contains "$LAST_LOG" "000000" "status is not the doubled 000000"
  assert_contains "$LAST_LOG" "Could not reach" "explains the network failure"
  teardown
}

test_policy_refresh_callback_failure_is_not_silent() {
  setup
  run_script "$CREATE_ROLE_SH" \
    LAUNCHPAD_INFRA_ID=infra-aaaa LAUNCHPAD_EXTERNAL_ID=infra-aaaa \
    LAUNCHPAD_CALLBACK_URL="https://launchpad.example/api/infrastructures/policy-refresh/callback" \
    LAUNCHPAD_API_KEY=key123 LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID" \
    LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER" FAKE_CURL_CODE=200
  assert_exit_zero "refresh callback 200 exits 0"
  assert_contains "$LAST_LOG" "Refresh recorded with Launchpad" "refresh success is reported"

  run_script "$CREATE_ROLE_SH" \
    LAUNCHPAD_INFRA_ID=infra-aaaa LAUNCHPAD_EXTERNAL_ID=infra-aaaa \
    LAUNCHPAD_CALLBACK_URL="https://launchpad.example/api/infrastructures/policy-refresh/callback" \
    LAUNCHPAD_API_KEY=key123 LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID" \
    LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER" FAKE_CURL_CODE=401 FAKE_CURL_BODY='{"error":"Invalid API key"}'
  assert_exit_nonzero "refresh callback rejection exits non-zero"
  assert_contains "$LAST_LOG" "script API key was rejected" "says the key was rejected"
  assert_not_contains "$LAST_LOG" "Setup Complete" "no success banner"
  teardown
}

# ── pre-flight: everything checkable runs before any AWS call ──

test_cut_off_command_is_caught_before_aws() {
  setup
  run_script "$CREATE_ROLE_SH" LAUNCHPAD_INFRA_ID=infra-aaaa LAUNCHPAD_EXTERNAL_ID=infra-aaaa \
    LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID" LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER"
  assert_exit_nonzero "missing token and API key exits non-zero"
  assert_contains "$LAST_LOG" "looks cut off" "tells the customer to copy the command again"
  [ ! -f "$STATE_DIR/calls.log" ] && pass "no AWS call before the cut-off check" || fail "aws was called"

  run_dashboard_command LAUNCHPAD_CALLBACK_URL=http://example.com/cb
  assert_exit_nonzero "plaintext callback URL exits non-zero"
  assert_contains "$LAST_LOG" "must be HTTPS" "explains the HTTPS requirement"
  [ ! -f "$STATE_DIR/calls.log" ] && pass "no AWS call before the HTTPS check" || fail "aws was called"
  teardown
}

test_missing_aws_cli_points_to_cloudshell() {
  setup
  run_dashboard_command PATH=/nonexistent
  assert_exit_nonzero "missing aws exits non-zero"
  assert_contains "$LAST_LOG" "CloudShell" "points to CloudShell"
  assert_contains "$LAST_LOG" "AWS CLI v2" "points to installing AWS CLI v2"
  teardown
}

test_not_logged_in_explains_how_to_log_in_and_changes_nothing() {
  setup
  run_dashboard_command FAKE_AWS_STS_FAIL=1
  assert_exit_nonzero "failed get-caller-identity exits non-zero"
  assert_contains "$LAST_LOG" "aws sso login" "tells a laptop user how to log in"
  assert_contains "$LAST_LOG" "CloudShell is always" "explains CloudShell cannot hit this"
  assert_no_iam_calls "no IAM call when identity cannot be read"
  teardown
}

test_required_permissions_are_listed() {
  setup
  run_dashboard_command
  assert_contains "$LAST_LOG" "iam:UpdateAssumeRolePolicy" "success run lists the permissions the caller needs"
  assert_contains "$LAST_LOG" "iam:CreatePolicyVersion" "list covers policy versioning"
  teardown
}

# ── swallowed errors are loud ──

test_attach_access_denied_fails_loudly() {
  setup
  run_dashboard_command FAKE_AWS_DENY=iam.attach-role-policy
  assert_exit_nonzero "AccessDenied on attach-role-policy exits non-zero"
  assert_contains "$LAST_LOG" "AccessDenied" "shows the AWS error"
  assert_contains "$LAST_LOG" "SCP" "mentions SCP / MFA as possible causes"
  assert_not_contains "$LAST_LOG" "Setup Complete" "no success banner with a permissionless role"
  [ ! -f "$STATE_DIR/curl.log" ] && pass "no callback after a failed attach" || fail "callback must not run"
  teardown
}

test_get_role_access_denied_is_not_treated_as_missing() {
  setup
  run_dashboard_command FAKE_AWS_DENY=iam.get-role
  assert_exit_nonzero "AccessDenied on get-role exits non-zero"
  assert_no_call "iam.create-role"
  teardown
}

test_get_policy_access_denied_is_not_treated_as_missing() {
  setup
  run_dashboard_command FAKE_AWS_DENY=iam.get-policy
  assert_exit_nonzero "AccessDenied on get-policy exits non-zero"
  assert_no_call "iam.create-policy"
  teardown
}

test_foreign_trust_statements_are_counted_in_a_warning() {
  setup
  cat > "$STATE_DIR/role.json" <<JSON
{
  "Role": {
    "AssumeRolePolicyDocument": {
      "Version": "2012-10-17",
      "Statement": [
        {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::${PLATFORM_ACCOUNT_ID}:user/${PLATFORM_USER}"},
         "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"sts:ExternalId": "infra-aaaa"}}},
        {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::999999999999:root"}, "Action": "sts:AssumeRole"},
        {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::888888888888:root"}, "Action": "sts:AssumeRole"}
      ]
    },
    "MaxSessionDuration": 3600,
    "Tags": []
  }
}
JSON
  run_dashboard_command
  assert_exit_zero "run against a role with foreign trust statements still completes"
  assert_contains "$LAST_LOG" "has 2 statement(s) that do not name the Launchpad platform" "warning counts the replaced statements"
  teardown

  setup
  run_dashboard_command
  run_dashboard_command
  assert_not_contains "$LAST_LOG" "WARNING: the existing trust policy" "no warning when only Launchpad's own statement exists"
  teardown
}

# ── truncated download executes nothing ──

test_truncated_download_executes_nothing() {
  setup
  head -n 700 "$CREATE_ROLE_SH" > "$STATE_DIR/truncated.sh"
  set +e
  env PATH="$TMP_BIN:$PATH" FAKE_AWS_STATE="$STATE_DIR" LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID" \
    LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER" LAUNCHPAD_EXTERNAL_ID=infra-aaaa \
    "$BASH_BIN" < "$STATE_DIR/truncated.sh" >"$STATE_DIR/last-run.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG=$(cat "$STATE_DIR/last-run.log")
  assert_exit_nonzero "a truncated script fails to parse"
  [ ! -f "$STATE_DIR/calls.log" ] && pass "a truncated script makes no AWS call" || fail "truncated script reached aws"

  set +e
  env PATH="$TMP_BIN:$PATH" FAKE_AWS_STATE="$STATE_DIR" LAUNCHPAD_PLATFORM_ACCOUNT_ID="$PLATFORM_ACCOUNT_ID" \
    LAUNCHPAD_PLATFORM_USER="$PLATFORM_USER" LAUNCHPAD_EXTERNAL_ID=infra-aaaa \
    "$BASH_BIN" < "$CREATE_ROLE_SH" >"$STATE_DIR/last-run.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG=$(cat "$STATE_DIR/last-run.log")
  assert_exit_zero "the full script piped into bash (curl | bash) runs"
  teardown
}

# ── delete_aws_role.sh ──

_install_launchpad_role() {
  run_dashboard_command
  [ "$LAST_EXIT" -eq 0 ] || { fail "setup for delete test failed"; echo "$LAST_LOG"; }
  echo '["v1","v2","v3"]' > "$STATE_DIR/policy-versions.json"
  echo '{"DefaultVersionId": "v2"}' > "$STATE_DIR/policy.json"
}

test_delete_removes_role_and_policy_in_the_right_order() {
  setup
  _install_launchpad_role
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_EXPECTED_ACCOUNT_ID=111111111111

  assert_exit_zero "delete succeeds (the stub rejects delete-role/delete-policy in the wrong order)"
  [ ! -f "$STATE_DIR/role.json" ] && pass "role is gone" || fail "role should be deleted"
  [ ! -f "$STATE_DIR/policy.json" ] && pass "policy is gone, including its non-default versions" || fail "policy should be deleted"
  assert_contains "$LAST_LOG" "deleted policy version v1" "deletes non-default versions first"

  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  assert_exit_zero "a second delete is a no-op"
  assert_contains "$LAST_LOG" "Nothing to remove" "second run says there is nothing left"
  teardown
}

test_delete_finishes_a_partial_removal() {
  setup
  _install_launchpad_role
  rm "$STATE_DIR/role.json"
  : > "$STATE_DIR/attached"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  assert_exit_zero "role already gone, policy still there: delete removes the policy"
  [ ! -f "$STATE_DIR/policy.json" ] && pass "leftover policy is removed" || fail "policy should be deleted"
  teardown
}

test_delete_refuses_cloudformation_managed_role() {
  setup
  _seed_cfn_managed_role
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  assert_exit_nonzero "refuses a CloudFormation-managed role"
  assert_contains "$LAST_LOG" "delete-stack" "points at deleting the stack"
  assert_no_call "iam.delete-role"
  teardown
}

test_delete_refuses_untagged_role_unless_forced() {
  setup
  _seed_legacy_role 3600 ecs_only
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  assert_exit_nonzero "refuses a role with no Launchpad tag"
  assert_contains "$LAST_LOG" "LAUNCHPAD_DELETE_UNTAGGED=1" "says how to override"
  assert_no_call "iam.delete-role"

  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_DELETE_UNTAGGED=1
  assert_exit_zero "override removes the untagged role"
  [ ! -f "$STATE_DIR/role.json" ] && pass "untagged role removed with the override" || fail "role should be deleted"
  teardown
}

test_delete_confirms_account_id() {
  setup
  _install_launchpad_role
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_EXPECTED_ACCOUNT_ID=222222222222
  assert_exit_nonzero "wrong account exits non-zero"
  assert_contains "$LAST_LOG" "created for account 222222222222" "names both accounts"
  assert_no_call "iam.delete-role"

  set +e
  setsid -w env PATH="$TMP_BIN:$PATH" FAKE_AWS_STATE="$STATE_DIR" "$BASH_BIN" "$DELETE_ROLE_SH" \
    </dev/null >"$STATE_DIR/last-run.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG=$(cat "$STATE_DIR/last-run.log")
  assert_exit_nonzero "without a terminal and without LAUNCHPAD_ASSUME_YES it refuses"
  assert_contains "$LAST_LOG" "LAUNCHPAD_ASSUME_YES=1" "says how to skip the prompt"
  assert_no_call "iam.delete-role"
  teardown
}

test_single_to_list_merge
test_dedupe_same_infra
test_compute_type_union_never_downgrades
test_legacy_role_detected_via_policy_document_alone
test_legacy_role_detected_via_max_session_alone
test_refuses_cloudformation_managed_role
test_missing_platform_account_id_fails_outside_mock
test_missing_platform_user_fails_outside_mock
test_mock_mode_falls_back_to_dev_placeholder_principal

test_wrong_account_aborts_before_any_iam_call
test_matching_expected_account_proceeds_and_banner_shows_it
test_callback_success_prints_banner_and_next_steps
test_callback_token_expired_guidance_and_exit
test_callback_assume_role_failed_says_how_long_to_wait
test_callback_account_mismatch_names_account
test_callback_server_error_shows_body
test_callback_explains_platform_aws_not_configured
test_mock_runs_report_mock_on_the_callback
test_callback_connect_failure_reports_000_once
test_policy_refresh_callback_failure_is_not_silent
test_cut_off_command_is_caught_before_aws
test_missing_aws_cli_points_to_cloudshell
test_not_logged_in_explains_how_to_log_in_and_changes_nothing
test_required_permissions_are_listed
test_attach_access_denied_fails_loudly
test_get_role_access_denied_is_not_treated_as_missing
test_get_policy_access_denied_is_not_treated_as_missing
test_foreign_trust_statements_are_counted_in_a_warning
test_truncated_download_executes_nothing
test_delete_removes_role_and_policy_in_the_right_order
test_delete_finishes_a_partial_removal
test_delete_refuses_cloudformation_managed_role
test_delete_refuses_untagged_role_unless_forced
test_delete_confirms_account_id

echo ""
if [ "$FAILURES" -gt 0 ]; then
  echo "$FAILURES assertion(s) failed."
  exit 1
fi
echo "All assertions passed."
