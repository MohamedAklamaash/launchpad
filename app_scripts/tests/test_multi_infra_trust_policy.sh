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

test_expired_login_says_so_and_how_to_fix_it() {
  setup
  run_dashboard_command FAKE_AWS_EXPIRED=iam.get-role
  assert_exit_nonzero "an expired token exits non-zero"
  assert_contains "$LAST_LOG" "ExpiredToken" "shows the AWS error"
  assert_contains "$LAST_LOG" "Your AWS login has expired" "names the cause"
  assert_contains "$LAST_LOG" "aws sso login" "says how to sign in again"
  assert_not_contains "$LAST_LOG" "missing a permission" "does not blame permissions"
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

_seed_state_backend() {
  mkdir -p "$STATE_DIR/buckets/launchpad-tf-state-111111111111-us-west-2" "$STATE_DIR/tables" "$STATE_DIR/tagged"
  for n in 1 2 3 4 5; do : > "$STATE_DIR/buckets/launchpad-tf-state-111111111111-us-west-2/state-$n"; done
  : > "$STATE_DIR/tables/us-west-2:launchpad-tf-locks-111111111111-us-west-2"
}

test_remove_all_deletes_state_backend() {
  setup
  _install_launchpad_role
  _seed_state_backend
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_REMOVE_ALL=1
  assert_exit_zero "remove-all succeeds"
  [ ! -d "$STATE_DIR/buckets/launchpad-tf-state-111111111111-us-west-2" ] \
    && pass "state bucket emptied (in batches) and deleted" || fail "state bucket should be gone"
  [ ! -f "$STATE_DIR/tables/us-west-2:launchpad-tf-locks-111111111111-us-west-2" ] \
    && pass "lock table deleted" || fail "lock table should be gone"
  [ ! -f "$STATE_DIR/role.json" ] && pass "role is gone too" || fail "role should be deleted"
  grep -qx us-west-2 "$STATE_DIR/tag-scans.log" && grep -qx us-east-1 "$STATE_DIR/tag-scans.log" \
    && pass "checks the state bucket's region and us-east-1 for tagged leftovers" || fail "tag scan regions wrong"
  assert_contains "$LAST_LOG" "verify_cleanup.sh" "points at the verifier"

  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_REMOVE_ALL=1
  assert_exit_zero "a second remove-all is a no-op"
  assert_contains "$LAST_LOG" "Nothing to remove" "second run says there is nothing left"
  teardown
}

test_remove_all_refuses_while_tagged_resources_remain() {
  setup
  _install_launchpad_role
  _seed_state_backend
  echo "arn:aws:ec2:us-west-2:111111111111:natgateway/nat-1" > "$STATE_DIR/tagged/us-west-2"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_REMOVE_ALL=1
  assert_exit_nonzero "refuses while Launchpad-tagged resources remain"
  assert_contains "$LAST_LOG" "natgateway/nat-1" "names the leftover"
  assert_contains "$LAST_LOG" "Delete everything" "says to destroy from the dashboard first"
  assert_no_call "iam.delete-role"
  assert_no_call "s3api.delete-bucket"

  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_REMOVE_ALL=1 LAUNCHPAD_FORCE=1
  assert_exit_zero "LAUNCHPAD_FORCE=1 overrides"
  assert_contains "$LAST_LOG" "NOT removed by this script" "says the leftovers stay"
  teardown
}

test_without_remove_all_state_backend_is_kept() {
  setup
  _install_launchpad_role
  _seed_state_backend
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_OTHER_INFRAS=2
  assert_exit_zero "plain delete succeeds"
  [ -d "$STATE_DIR/buckets/launchpad-tf-state-111111111111-us-west-2" ] \
    && pass "state bucket kept without LAUNCHPAD_REMOVE_ALL" || fail "state bucket must be kept"
  assert_no_call "resourcegroupstaggingapi.get-resources"
  assert_contains "$LAST_LOG" "2 other Launchpad infrastructure(s) use this account" "warns about other infrastructures"
  assert_contains "$LAST_LOG" "LAUNCHPAD_REMOVE_ALL=1" "says how to remove the state too"
  teardown
}

_add_trust_statement() {
  # $1: principal Federated ARN, $2: the :sub condition key, $3: the sub value. Adds another install's statement.
  python3 - "$STATE_DIR/role.json" "$1" "$2" "$3" <<'PYEOF'
import json, sys
path, arn, key, sub = sys.argv[1:]
role = json.load(open(path))
role["Role"]["AssumeRolePolicyDocument"]["Statement"].append({
    "Effect": "Allow", "Principal": {"Federated": arn}, "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {"StringEquals": {key: sub, key.replace(":sub", ":aud"): "sts.amazonaws.com"}}})
json.dump(role, open(path, "w"))
PYEOF
}

_assert_shared_role_kept() {
  [ -f "$STATE_DIR/role.json" ] && pass "role is kept" || fail "role must be kept"
  [ -f "$STATE_DIR/policy.json" ] && pass "policy is kept" || fail "policy must be kept"
  assert_no_call "iam.detach-role-policy"
  assert_no_call "iam.delete-role"
  assert_no_call "iam.delete-policy"
  assert_no_call "iam.delete-open-id-connect-provider"
  assert_no_call "s3api.delete-bucket"
}

test_delete_keeps_a_role_another_infrastructure_trusts() {
  setup
  _install_launchpad_role
  run_create_role infra-bbbb ecs_fargate
  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_INFRA_ID=infra-aaaa
  assert_exit_zero "a shared role is not an error"
  _assert_shared_role_kept
  assert_contains "$LAST_LOG" "is shared, so it is NOT being deleted" "says plainly the role stays"
  assert_contains "$LAST_LOG" "removed infra-aaaa from the trust policy" "removes this infrastructure's own statement"
  local trust
  trust=$(cat "$STATE_DIR/last-applied-trust-policy.json")
  assert_contains "$trust" "infra-bbbb" "the other infrastructure keeps its trust"
  assert_not_contains "$trust" "infra-aaaa" "this infrastructure's trust is gone"

  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_INFRA_ID=infra-aaaa
  assert_exit_zero "running again is a no-op"
  assert_contains "$LAST_LOG" "Already gone: no trust statement for infra-aaaa" "second run finds nothing of ours"
  teardown
}

test_delete_keeps_everything_when_the_role_is_shared_and_the_infra_is_unknown() {
  setup
  _install_launchpad_role
  run_create_role infra-bbbb ecs_fargate
  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  assert_exit_zero "shared role without an infrastructure id exits cleanly"
  _assert_shared_role_kept
  assert_no_call "iam.update-assume-role-policy"
  assert_contains "$LAST_LOG" "LAUNCHPAD_INFRA_ID" "says how to remove only this infrastructure's statement"
  teardown
}

test_delete_keeps_a_role_another_issuer_trusts_even_with_remove_all() {
  setup
  _install_launchpad_role
  _seed_state_backend
  echo "arn:aws:iam::111111111111:oidc-provider/other.example.test" > "$STATE_DIR/other-oidc-providers.txt"
  _add_trust_statement "arn:aws:iam::111111111111:oidc-provider/other.example.test" "other.example.test:sub" "infra:zzzz"
  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_REMOVE_ALL=1 LAUNCHPAD_INFRA_ID=infra-aaaa \
    LAUNCHPAD_OIDC_ISSUER=https://launchpad.example.test
  assert_exit_zero "another issuer's statement keeps the role"
  _assert_shared_role_kept
  [ -d "$STATE_DIR/buckets/launchpad-tf-state-111111111111-us-west-2" ] \
    && pass "state bucket is kept" || fail "state bucket must be kept"
  assert_no_call "dynamodb.delete-table"
  assert_contains "$LAST_LOG" "another issuer (other.example.test)" "names the other issuer"
  teardown
}

test_delete_keeps_a_role_with_a_second_subject_on_the_same_issuer() {
  setup
  _install_launchpad_role
  echo "arn:aws:iam::111111111111:oidc-provider/launchpad.example.test" > "$STATE_DIR/other-oidc-providers.txt"
  _add_trust_statement "arn:aws:iam::111111111111:oidc-provider/launchpad.example.test" "launchpad.example.test:sub" "infra:other"
  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_INFRA_ID=infra-aaaa LAUNCHPAD_OIDC_ISSUER=https://launchpad.example.test
  assert_exit_zero "a second subject keeps the role"
  _assert_shared_role_kept
  assert_contains "$LAST_LOG" "names 1 other infrastructure(s)" "counts the other infrastructure"
  teardown
}

test_delete_keeps_a_role_whose_trust_policy_cannot_be_read() {
  setup
  _install_launchpad_role
  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_INFRA_ID=infra-aaaa FAKE_AWS_TRUST_READ_FAIL=1
  assert_exit_zero "an unreadable trust policy is not an error"
  _assert_shared_role_kept
  assert_no_call "iam.update-assume-role-policy"
  assert_contains "$LAST_LOG" "could not be read" "says why the role stays"
  teardown
}

test_delete_removes_a_role_only_this_infrastructure_trusts() {
  setup
  _install_launchpad_role
  : > "$STATE_DIR/calls.log"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_INFRA_ID=infra-aaaa
  assert_exit_zero "sole user: delete succeeds"
  [ ! -f "$STATE_DIR/role.json" ] && pass "role is gone" || fail "role should be deleted"
  [ ! -f "$STATE_DIR/policy.json" ] && pass "policy is gone" || fail "policy should be deleted"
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
test_expired_login_says_so_and_how_to_fix_it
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
test_remove_all_deletes_state_backend
test_remove_all_refuses_while_tagged_resources_remain
test_without_remove_all_state_backend_is_kept
test_delete_keeps_a_role_another_infrastructure_trusts
test_delete_keeps_everything_when_the_role_is_shared_and_the_infra_is_unknown
test_delete_keeps_a_role_another_issuer_trusts_even_with_remove_all
test_delete_keeps_a_role_with_a_second_subject_on_the_same_issuer
test_delete_keeps_a_role_whose_trust_policy_cannot_be_read
test_delete_removes_a_role_only_this_infrastructure_trusts

echo ""
# ── Keyless trust (LAUNCHPAD_TRUST_MODE=web_identity) ───────────────────────────────

ISSUER="https://launchpad.example.test"
OIDC_ARN="arn:aws:iam::111111111111:oidc-provider/launchpad.example.test"

run_keyless() {
  run_script "$CREATE_ROLE_SH" \
    LAUNCHPAD_INFRA_ID=infra-aaaa LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_ONBOARDING_TOKEN=tok123 \
    LAUNCHPAD_COMPUTE_TYPE=ecs_fargate LAUNCHPAD_TRUST_MODE=web_identity LAUNCHPAD_OIDC_ISSUER="$ISSUER" \
    "$@"
}

trust_check() {
  python3 - "$STATE_DIR/last-applied-trust-policy.json" "$@"
}

test_keyless_fresh_account_creates_provider_and_pinned_trust() {
  setup
  run_keyless FAKE_CURL_CODE=202
  [ "$LAST_EXIT" = 0 ] && pass "keyless onboarding succeeds without platform account/user" \
    || { fail "keyless onboarding failed"; echo "$LAST_LOG"; }
  python3 - "$STATE_DIR/oidc-provider.json" "$OIDC_ARN" <<'PYEOF'
import json, sys
p = json.load(open(sys.argv[1]))
assert p["Arn"] == sys.argv[2] and p["ClientIDList"] == ["sts.amazonaws.com"], p
print("ok - IAM OIDC provider created for the issuer with audience sts.amazonaws.com")
PYEOF
  [ ! -f "$STATE_DIR/oidc-thumbprint-passed" ] && pass "no thumbprint is passed (IAM verifies the issuer's CA itself)" \
    || fail "a thumbprint was passed"
  trust_check "$OIDC_ARN" <<'PYEOF'
import json, sys
doc = json.load(open(sys.argv[1]))
(s,) = doc["Statement"]
assert s["Principal"] == {"Federated": sys.argv[2]}, s
assert s["Action"] == "sts:AssumeRoleWithWebIdentity", s
assert s["Condition"] == {"StringEquals": {"launchpad.example.test:aud": "sts.amazonaws.com",
                                           "launchpad.example.test:sub": ["infra:infra-aaaa"]}}, s
print("ok - trust is one federated statement pinning aud and sub with StringEquals, no IAM user")
PYEOF
  assert_contains "$(cat "$STATE_DIR/curl.log")" '"trust_mode":"web_identity"' "callback reports web_identity"
  assert_not_contains "$LAST_LOG" "Platform user" "banner names no platform user"
  assert_contains "$LAST_LOG" "keyless (Launchpad OIDC issuer $ISSUER)" "banner names the issuer"
  teardown
}

test_keyless_second_infra_appends_subject_and_reuses_provider() {
  setup
  run_keyless FAKE_CURL_CODE=202
  run_keyless FAKE_CURL_CODE=202 LAUNCHPAD_INFRA_ID=infra-bbbb
  trust_check <<'PYEOF'
import json, sys
(s,) = json.load(open(sys.argv[1]))["Statement"]
subs = s["Condition"]["StringEquals"]["launchpad.example.test:sub"]
assert subs == ["infra:infra-aaaa", "infra:infra-bbbb"], subs
print("ok - a second infrastructure is appended to the subject list, no duplicates")
PYEOF
  assert_contains "$(cat "$STATE_DIR/calls.log")" "iam.add-client-id-to-open-id-connect-provider" \
    "an existing provider is reused (client id ensured)"
  teardown
}

test_keyless_migration_keeps_other_external_ids_and_drops_its_own_after_confirmation() {
  setup
  run_create_role "infra-aaaa" "ecs_fargate"
  run_create_role "infra-bbbb" "ecs_fargate"
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  [ "$LAST_EXIT" = 0 ] && pass "migration run succeeds" || { fail "migration run failed"; echo "$LAST_LOG"; }
  trust_check "$PLATFORM_ACCOUNT_ID" "$PLATFORM_USER" <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
aws = [s for s in statements if "AWS" in s["Principal"]]
fed = [s for s in statements if "Federated" in s["Principal"]]
assert aws[0]["Principal"]["AWS"] == f"arn:aws:iam::{sys.argv[2]}:user/{sys.argv[3]}", aws
assert aws[0]["Condition"]["StringEquals"]["sts:ExternalId"] == ["infra-bbbb"], aws
assert fed[0]["Condition"]["StringEquals"]["launchpad.example.test:sub"] == ["infra:infra-aaaa"], fed
print("ok - after Launchpad confirms, this infra's ExternalId is gone; the other infra's stays, same principal")
PYEOF
  assert_contains "$LAST_LOG" "Removed this infrastructure's old ExternalId trust" "migration says it removed the old trust"
  assert_not_contains "$LAST_LOG" "WARNING: the existing trust policy" "no foreign-statement warning for Launchpad's own statements"
  teardown
}

test_keyless_migration_keeps_external_id_when_launchpad_refuses() {
  setup
  run_create_role "infra-aaaa" "ecs_fargate"
  run_keyless FAKE_CURL_CODE=409 FAKE_CURL_BODY='{"error":"not yet","code":"trust_pending"}'
  [ "$LAST_EXIT" != 0 ] && pass "a refused callback fails the run" || fail "refused callback exited 0"
  trust_check <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
aws = [s for s in statements if "AWS" in s["Principal"]]
assert aws and aws[0]["Condition"]["StringEquals"]["sts:ExternalId"] == ["infra-aaaa"], statements
assert any("Federated" in s["Principal"] for s in statements), statements
print("ok - without Launchpad's confirmation both trusts stay, so the infrastructure keeps working")
PYEOF
  teardown
}

test_external_id_run_with_issuer_keeps_keyless_statement() {
  setup
  run_keyless FAKE_CURL_CODE=202
  run_dashboard_command FAKE_CURL_CODE=202 LAUNCHPAD_INFRA_ID=infra-bbbb LAUNCHPAD_EXTERNAL_ID=infra-bbbb \
    LAUNCHPAD_OIDC_ISSUER="$ISSUER"
  trust_check <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
assert [s["Condition"]["StringEquals"].get("sts:ExternalId") for s in statements if "AWS" in s["Principal"]] == [["infra-bbbb"]]
fed = [s for s in statements if "Federated" in s["Principal"]]
assert fed and fed[0]["Condition"]["StringEquals"]["launchpad.example.test:sub"] == ["infra:infra-aaaa"], statements
print("ok - an external_id run on a shared role keeps the keyless infrastructure's statement")
PYEOF
  assert_contains "$(cat "$STATE_DIR/curl.log")" '"trust_mode":"external_id"' "external_id run reports external_id"
  teardown
}

test_keyless_preflight_refuses_bad_input_before_aws() {
  setup
  run_keyless LAUNCHPAD_OIDC_ISSUER=
  assert_contains "$LAST_LOG" "needs LAUNCHPAD_OIDC_ISSUER" "web_identity without an issuer is refused"
  for bad in "http://launchpad.example.test" "https://launchpad.example.test/path" "https://Launchpad.example.test"; do
    run_keyless LAUNCHPAD_OIDC_ISSUER="$bad"
    [ "$LAST_EXIT" != 0 ] && pass "issuer $bad refused" || fail "issuer $bad accepted"
  done
  run_keyless LAUNCHPAD_TRUST_MODE=root
  assert_contains "$LAST_LOG" "LAUNCHPAD_TRUST_MODE must be" "unknown trust mode refused"
  run_keyless LAUNCHPAD_INFRA_ID='x"y' LAUNCHPAD_CALLBACK_URL= LAUNCHPAD_ONBOARDING_TOKEN=
  assert_contains "$LAST_LOG" "needs LAUNCHPAD_INFRA_ID" "an infra id that is not [A-Za-z0-9-] is refused"
  [ ! -f "$STATE_DIR/calls.log" ] && pass "no AWS call was made by any refused run" \
    || { fail "AWS was called"; cat "$STATE_DIR/calls.log"; }
  teardown
}

test_keyless_lists_oidc_permissions_and_aborts_on_denial() {
  setup
  run_keyless FAKE_AWS_DENY=iam.create-open-id-connect-provider
  [ "$LAST_EXIT" != 0 ] && pass "denied provider creation fails the run" || fail "denied provider creation exited 0"
  assert_contains "$LAST_LOG" "iam:CreateOpenIDConnectProvider" "required permissions list the OIDC actions"
  assert_not_contains "$(cat "$STATE_DIR/calls.log")" "iam.create-role" "no role is created without the provider"
  teardown
}

test_keyless_mock_reports_web_identity_without_aws() {
  setup
  run_keyless FAKE_CURL_CODE=202 LAUNCHPAD_MOCK=1 LAUNCHPAD_ACCOUNT_ID=111111111111
  assert_contains "$(cat "$STATE_DIR/curl.log")" '"trust_mode":"web_identity","mock":true' "mock run reports web_identity"
  [ ! -f "$STATE_DIR/calls.log" ] && pass "mock keyless run makes no AWS call" || fail "mock run called AWS"
  teardown
}

test_keyless_fresh_account_creates_provider_and_pinned_trust
test_keyless_second_infra_appends_subject_and_reuses_provider
test_keyless_migration_keeps_other_external_ids_and_drops_its_own_after_confirmation
test_keyless_migration_keeps_external_id_when_launchpad_refuses
test_external_id_run_with_issuer_keeps_keyless_statement
test_keyless_preflight_refuses_bad_input_before_aws
test_keyless_lists_oidc_permissions_and_aborts_on_denial
test_keyless_mock_reports_web_identity_without_aws

seed_role() {
  python3 - "$STATE_DIR/role.json" "$@" <<'PYEOF'
import json, sys
statements = [json.loads(x) for x in sys.argv[2:]]
json.dump({"Role": {"AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": statements},
                    "MaxSessionDuration": 3600, "Tags": []}}, open(sys.argv[1], "w"))
PYEOF
}

LP_EXT='{"Effect":"Allow","Principal":{"AWS":"arn:aws:iam::210987654321:user/launchpad-platform"},"Action":"sts:AssumeRole","Condition":{"StringEquals":{"sts:ExternalId":["infra-bbbb"]}}}'
OTHER_TEAM='{"Effect":"Allow","Principal":{"AWS":"arn:aws:iam::999999999999:role/ci-deployer"},"Action":"sts:AssumeRole"}'

test_keyless_migration_keeps_external_id_without_launchpad_confirmation() {
  setup
  run_create_role "infra-aaaa" "ecs_fargate"
  run_keyless FAKE_CURL_CODE=200 FAKE_CURL_BODY='{"status":"already_queued"}'
  [ "$LAST_EXIT" = 0 ] && pass "a 2xx without trust_mode still succeeds" || fail "2xx without trust_mode failed"
  assert_contains "$LAST_LOG" "did not confirm keyless trust" "the script says why it kept the ExternalId"
  trust_check <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
assert [s["Condition"]["StringEquals"]["sts:ExternalId"] for s in statements if "AWS" in s["Principal"]] == [["infra-aaaa"]]
print("ok - without Launchpad confirming keyless trust, the ExternalId is kept")
PYEOF
  teardown
}

test_keyless_discovery_ignores_a_foreign_assume_role_statement_listed_first() {
  setup
  seed_role "$OTHER_TEAM" "$LP_EXT"
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  trust_check <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
aws = [s for s in statements if "AWS" in s["Principal"]]
assert len(aws) == 1, statements
assert aws[0]["Principal"]["AWS"] == "arn:aws:iam::210987654321:user/launchpad-platform", aws
assert aws[0]["Condition"]["StringEquals"]["sts:ExternalId"] == ["infra-bbbb"], aws
print("ok - Launchpad's ExternalId statement is found behind another team's statement and kept as is")
PYEOF
  assert_contains "$LAST_LOG" "1 statement(s) that do not name the Launchpad platform" "the other team's statement is warned about as foreign"
  teardown
}

test_keyless_discovery_refuses_to_guess_between_principals() {
  setup
  seed_role "$LP_EXT" '{"Effect":"Allow","Principal":{"AWS":"arn:aws:iam::888888888888:user/someone"},"Action":"sts:AssumeRole","Condition":{"StringEquals":{"sts:ExternalId":["x"]}}}'
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  assert_contains "$LAST_LOG" "could not tell which ExternalId statement" "ambiguous principals are not guessed"
  trust_check <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
assert not any("AWS" in s["Principal"] for s in statements), statements
print("ok - with ambiguous principals nothing is rebuilt under a guessed principal")
PYEOF
  teardown
}

test_keyless_migration_keeps_external_id_without_launchpad_confirmation
test_keyless_discovery_ignores_a_foreign_assume_role_statement_listed_first
test_keyless_discovery_refuses_to_guess_between_principals

test_delete_removes_the_launchpad_oidc_provider_when_unused() {
  setup
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  assert_exit_zero "delete succeeds on a keyless role"
  [ ! -f "$STATE_DIR/oidc-provider.json" ] && pass "the script-created OIDC provider is deleted" \
    || { fail "OIDC provider left behind"; echo "$LAST_LOG"; }
  assert_contains "$LAST_LOG" "deleted IAM OIDC provider $OIDC_ARN" "delete names the provider it removed"
  teardown
}

test_delete_keeps_a_provider_another_role_trusts() {
  setup
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 FAKE_AWS_OTHER_TRUSTING_ROLE=team-ci
  [ -f "$STATE_DIR/oidc-provider.json" ] && pass "a provider still trusted by another role is kept" || fail "provider deleted"
  assert_contains "$LAST_LOG" "still trusted by: team-ci" "delete says which role still trusts it"
  teardown
}

test_delete_never_touches_a_provider_the_script_did_not_create() {
  setup
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  python3 -c "import json;p='$STATE_DIR/oidc-provider.json';d=json.load(open(p));d['Tags']=[];json.dump(d,open(p,'w'))"
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1
  [ -f "$STATE_DIR/oidc-provider.json" ] && pass "an untagged (customer) provider is kept" || fail "untagged provider deleted"
  assert_contains "$LAST_LOG" "not created by Launchpad's script" "delete explains why it kept it"
  teardown
}

test_delete_finds_the_provider_from_the_issuer_when_the_role_is_gone() {
  setup
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 FAKE_AWS_OTHER_TRUSTING_ROLE=team-ci
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_OIDC_ISSUER="$ISSUER"
  assert_exit_zero "a later run with only the issuer succeeds"
  [ ! -f "$STATE_DIR/oidc-provider.json" ] && pass "the leftover provider is found from LAUNCHPAD_OIDC_ISSUER and deleted" \
    || { fail "provider not found from the issuer"; echo "$LAST_LOG"; }
  teardown
}

test_delete_keeps_the_oidc_provider_when_asked() {
  setup
  run_keyless FAKE_CURL_CODE=202 FAKE_CURL_BODY='{"status":"accepted","trust_mode":"web_identity"}'
  run_script "$DELETE_ROLE_SH" LAUNCHPAD_ASSUME_YES=1 LAUNCHPAD_REMOVE_OIDC_PROVIDER=0
  assert_exit_zero "delete succeeds and keeps the provider"
  [ -f "$STATE_DIR/oidc-provider.json" ] && pass "LAUNCHPAD_REMOVE_OIDC_PROVIDER=0 keeps the OIDC provider" \
    || fail "OIDC provider should be kept"
  [ ! -f "$STATE_DIR/role.json" ] && pass "role is still removed" || fail "role should be deleted"
  assert_contains "$LAST_LOG" "you chose to keep it" "says it was kept on purpose"
  teardown
}

test_delete_removes_the_launchpad_oidc_provider_when_unused
test_delete_keeps_the_oidc_provider_when_asked
test_delete_keeps_a_provider_another_role_trusts
test_delete_never_touches_a_provider_the_script_did_not_create
test_delete_finds_the_provider_from_the_issuer_when_the_role_is_gone

# ── Another Launchpad install on the same role ──────────────────────────────────────

OTHER_ARN="arn:aws:iam::111111111111:oidc-provider/other.launchpad.example"

seed_role_with_other_install() {
  echo "$OTHER_ARN" > "$STATE_DIR/other-oidc-providers.txt"
  cat > "$STATE_DIR/role.json" <<JSON
{
  "Role": {
    "AssumeRolePolicyDocument": {
      "Version": "2012-10-17",
      "Statement": [
        {"Effect": "Allow", "Principal": {"Federated": "$OTHER_ARN"},
         "Action": "sts:AssumeRoleWithWebIdentity",
         "Condition": {"StringEquals": {"other.launchpad.example:aud": "sts.amazonaws.com",
                                         "other.launchpad.example:sub": "infra:other-infra-1"}}}
      ]
    },
    "MaxSessionDuration": 3600,
    "Tags": []
  }
}
JSON
}

test_another_launchpad_installs_trust_statement_is_kept() {
  setup
  seed_role_with_other_install
  run_keyless FAKE_CURL_CODE=202
  assert_exit_zero "keyless run on a role another Launchpad install already trusts completes"
  assert_not_contains "$LAST_LOG" "WARNING: the existing trust policy" "the other install's statement is not called foreign"
  assert_contains "$LAST_LOG" "Keeping 1 trust statement(s) of other Launchpad installs" "the run says it kept them"
  trust_check "$OTHER_ARN" "$OIDC_ARN" <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
by_arn = {s["Principal"]["Federated"]: s for s in statements if "Federated" in s["Principal"]}
other = by_arn[sys.argv[2]]["Condition"]["StringEquals"]
assert other["other.launchpad.example:sub"] == "infra:other-infra-1", other
ours = by_arn[sys.argv[3]]["Condition"]["StringEquals"]
assert ours["launchpad.example.test:sub"] == ["infra:infra-aaaa"], ours
print("ok - the other install's statement is carried over unchanged next to this infrastructure's own")
PYEOF
  run_keyless FAKE_CURL_CODE=202
  trust_check "$OTHER_ARN" <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
assert len([s for s in statements if s["Principal"].get("Federated") == sys.argv[2]]) == 1, statements
print("ok - a re-run does not duplicate the other install's statement")
PYEOF
  teardown
}

test_a_non_launchpad_federated_statement_is_still_warned_about_and_replaced() {
  setup
  echo "$OTHER_ARN" > "$STATE_DIR/other-oidc-providers.txt"
  cat > "$STATE_DIR/role.json" <<JSON
{
  "Role": {
    "AssumeRolePolicyDocument": {
      "Version": "2012-10-17",
      "Statement": [
        {"Effect": "Allow", "Principal": {"Federated": "$OTHER_ARN"},
         "Action": "sts:AssumeRoleWithWebIdentity",
         "Condition": {"StringEquals": {"other.launchpad.example:sub": "repo:acme/app:ref:refs/heads/main"}}}
      ]
    },
    "MaxSessionDuration": 3600,
    "Tags": []
  }
}
JSON
  run_keyless FAKE_CURL_CODE=202
  assert_contains "$LAST_LOG" "has 1 statement(s) that do not name the Launchpad platform" "a customer's own federated statement is still warned about"
  trust_check "$OTHER_ARN" <<'PYEOF'
import json, sys
statements = json.load(open(sys.argv[1]))["Statement"]
assert all(s["Principal"].get("Federated") != sys.argv[2] for s in statements), statements
print("ok - a non-Launchpad federated statement is replaced as before")
PYEOF
  teardown
}

test_the_infra_prefix_matches_the_policy_data() {
  local prefix
  prefix=$(python3 -c "import json;print(json.load(open('$REPO_ROOT/deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json'))['web_identity_trust']['subject_prefix'])")
  [ "$prefix" = "infra:" ] && pass "the script's kept-statement prefix equals web_identity_trust.subject_prefix" \
    || fail "subject_prefix is $prefix; update create_aws_role.sh's infra:?* match"
}

test_another_launchpad_installs_trust_statement_is_kept
test_a_non_launchpad_federated_statement_is_still_warned_about_and_replaced
test_the_infra_prefix_matches_the_policy_data

if [ "$FAILURES" -gt 0 ]; then
  echo "$FAILURES assertion(s) failed."
  exit 1
fi
echo "All assertions passed."
