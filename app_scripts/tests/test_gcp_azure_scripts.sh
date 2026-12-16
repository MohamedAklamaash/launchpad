#!/bin/bash
# Exercises create_gcp_service_account.sh and create_azure_service_principal.sh against
# stubbed `gcloud` (fake_gcloud.sh), `az` (fake_az.sh) and `curl` (fake_curl.sh): grants match
# the policy data, reruns converge without duplicates, preflight failures change nothing, mock
# and dry-run make no cloud changes, the callback payload is the contract shape, and the Azure
# client secret reaches only the callback body.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
GCP_SH="$REPO_ROOT/app_scripts/create_gcp_service_account.sh"
AZURE_SH="$REPO_ROOT/app_scripts/create_azure_service_principal.sh"
GCP_POLICY_VERSION="$(sed -n 's/^POLICY_VERSION=//p' "$GCP_SH")"
CALLBACK_URL="https://launchpad.example/api/infrastructures/onboarding/callback"
INFRA_ID="0193a5b2-7c41-7d3e-9f00-112233445566"
BASH_BIN="$(command -v bash)"
FAILURES=0

pass() { echo "ok - $1"; }
fail() { echo "FAIL - $1"; FAILURES=$((FAILURES + 1)); }
assert_contains() {
  case "$1" in *"$2"*) pass "$3" ;; *) fail "$3 (expected: $2)"; echo "--- actual ---"; echo "$1"; echo "---" ;; esac
}
assert_not_contains() {
  case "$1" in *"$2"*) fail "$3 (did not expect: $2)"; echo "--- actual ---"; echo "$1"; echo "---" ;; *) pass "$3" ;; esac
}
assert_eq() { [ "$1" = "$2" ] && pass "$3" || fail "$3 (expected '$2', got '$1')"; }
assert_exit_zero() { [ "$LAST_EXIT" = 0 ] && pass "$1" || { fail "$1 (exit $LAST_EXIT)"; echo "$LAST_LOG"; }; }
assert_exit_nonzero() { [ "$LAST_EXIT" != 0 ] && pass "$1" || fail "$1 (exit 0)"; }

setup() {
  STATE_DIR="$(mktemp -d)"
  TMP_BIN="$STATE_DIR/bin"
  mkdir -p "$TMP_BIN" "$STATE_DIR/gcloud" "$STATE_DIR/az" "$STATE_DIR/tmp"
  cp "$SCRIPT_DIR/fake_gcloud.sh" "$TMP_BIN/gcloud"
  cp "$SCRIPT_DIR/fake_az.sh" "$TMP_BIN/az"
  cp "$SCRIPT_DIR/fake_curl.sh" "$TMP_BIN/curl"
  chmod +x "$TMP_BIN/gcloud" "$TMP_BIN/az" "$TMP_BIN/curl"
}
teardown() { rm -rf "$STATE_DIR"; }

run_script() {
  local script="$1"; shift
  set +e
  env PATH="$TMP_BIN:$PATH" TMPDIR="$STATE_DIR/tmp" FAKE_GCLOUD_STATE="$STATE_DIR/gcloud" \
    FAKE_AZ_STATE="$STATE_DIR/az" FAKE_CURL_LOG="$STATE_DIR/curl.log" LAUNCHPAD_RETRY_SLEEP=0 \
    FAKE_CURL_ARGV_LOG="$STATE_DIR/curl-argv.log" FAKE_CURL_HEADERS_LOG="$STATE_DIR/curl-headers.log" \
    "$@" "$BASH_BIN" "$script" ${SCRIPT_ARGS:-} >"$STATE_DIR/last-run.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG="$(cat "$STATE_DIR/last-run.log")"
}
run_gcp() {
  run_script "$GCP_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_COMPUTE_TYPE=gke_autopilot "$@"
}
run_azure() {
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_COMPUTE_TYPE=aks LAUNCHPAD_RESOURCE_GROUP=launchpad-demo "$@"
}
calls() { cat "$STATE_DIR/$1/calls.log" 2>/dev/null || true; }
payload_field() { tail -1 "$STATE_DIR/curl.log" | python3 -c "import json,sys; d=json.load(sys.stdin); print(eval('d' + sys.argv[1]))" "$1"; }
policy_roles() {
  python3 - "$REPO_ROOT" "$@" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("p", sys.argv[1] + "/deployment-services/infrastructure-service/api/cloud_providers/gcp/policy_data.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
print("\n".join(getattr(m, sys.argv[2])(sys.argv[3])))
PY
}
GCP_DEPLOYER="launchpad-deployer@demo-proj.iam.gserviceaccount.com"
GCP_RUNTIME="launchpad-runtime@demo-proj.iam.gserviceaccount.com"
GCP_BUILDER="launchpad-builder@demo-proj.iam.gserviceaccount.com"

test_gcp_fresh_run_grants_exactly_the_policy() {
  setup
  run_gcp
  assert_exit_zero "gcp: fresh run succeeds"
  assert_contains "$(calls gcloud)" "services enable artifactregistry.googleapis.com" "gcp: enables the policy's APIs"
  [ -f "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER" ] && [ -f "$STATE_DIR/gcloud/sa/$GCP_RUNTIME" ] \
    && pass "gcp: creates both service accounts" || fail "gcp: service accounts missing"
  assert_eq "$(cut -f1 "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER" | sort)" \
    "$(policy_roles deployer_project_roles gke_autopilot)" "gcp: deployer has exactly the gke_autopilot roles"
  assert_eq "$(cut -f1 "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_RUNTIME" | sort)" \
    "$(policy_roles runtime_project_roles gke_autopilot)" "gcp: runtime has exactly its roles"
  assert_eq "$(cat "$STATE_DIR/gcloud/sa-bindings")" \
    "$GCP_RUNTIME serviceAccount:$GCP_DEPLOYER roles/iam.serviceAccountUser
$GCP_BUILDER serviceAccount:$GCP_DEPLOYER roles/iam.serviceAccountUser" "gcp: actAs only on the runtime and builder accounts"
  assert_not_contains "$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "serviceAccountUser" \
    "gcp: no project-wide actAs"
  assert_eq "$(payload_field "['provider']")" "gcp" "gcp: callback provider"
  assert_eq "$(payload_field "['account_id']")" "demo-proj" "gcp: callback account_id is the project"
  assert_eq "$(payload_field "['identity']['service_account_email']")" "$GCP_DEPLOYER" "gcp: callback identity email"
  assert_eq "$(payload_field "['identity']['project_number']")" "123456789012" "gcp: callback project number"
  assert_eq "$(payload_field "['policy_version']")" "$GCP_POLICY_VERSION" "gcp: callback policy_version"
  assert_eq "$(payload_field "['mock']")" "False" "gcp: callback mock=false"
  assert_contains "$LAST_LOG" "To undo later" "gcp: prints undo instructions"
  teardown
}

test_gcp_rerun_is_idempotent() {
  setup
  run_gcp
  : > "$STATE_DIR/gcloud/calls.log"
  run_gcp
  assert_exit_zero "gcp: rerun succeeds"
  assert_not_contains "$(calls gcloud)" "service-accounts create" "gcp: rerun creates no service account"
  assert_not_contains "$(calls gcloud)" "projects add-iam-policy-binding" "gcp: rerun adds no duplicate role"
  teardown
}

test_gcp_rerun_removes_stale_roles() {
  setup
  run_gcp
  echo "roles/editor" >> "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER"
  run_gcp
  assert_not_contains "$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "roles/editor" \
    "gcp: a role outside the policy is removed"
  assert_contains "$LAST_LOG" "removing roles/editor" "gcp: says what it removed"
  teardown
}

test_gcp_cloud_run_roles() {
  setup
  run_gcp LAUNCHPAD_COMPUTE_TYPE=cloud_run
  local roles; roles="$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")"
  assert_contains "$roles" "roles/run.admin" "gcp cloud_run: run.admin granted"
  assert_not_contains "$roles" "roles/container.admin" "gcp cloud_run: no GKE admin"
  teardown
}

test_gcp_preflight_failures_change_nothing() {
  setup
  run_gcp FAKE_GCLOUD_LOGGED_OUT=1
  assert_exit_nonzero "gcp: signed-out gcloud fails"
  assert_contains "$LAST_LOG" "gcloud auth login" "gcp: tells you to sign in"
  assert_not_contains "$(calls gcloud)" "services enable" "gcp: signed out changes nothing"
  run_gcp LAUNCHPAD_EXPECTED_PROJECT_ID=other-proj
  assert_exit_nonzero "gcp: wrong project fails"
  assert_contains "$LAST_LOG" "created for project 'other-proj'" "gcp: names both projects"
  assert_not_contains "$(calls gcloud)" "services enable" "gcp: wrong project changes nothing"
  run_gcp LAUNCHPAD_COMPUTE_TYPE=eks
  assert_exit_nonzero "gcp: unknown compute type fails"
  assert_contains "$LAST_LOG" "gke_autopilot, cloud_run, gce" "gcp: lists valid compute types"
  teardown
}

test_gcp_permission_denied_is_readable() {
  setup
  run_gcp FAKE_GCLOUD_DENY=add-iam-policy-binding
  assert_exit_nonzero "gcp: permission denied fails"
  assert_contains "$LAST_LOG" "You need Owner on the project" "gcp: explains the missing permission"
  assert_contains "$LAST_LOG" "run the same command again" "gcp: says rerunning is safe"
  [ -f "$STATE_DIR/curl.log" ] && fail "gcp: no callback after a failure" || pass "gcp: no callback after a failure"
  teardown
}

test_gcp_mock_and_dry_run() {
  setup
  run_gcp LAUNCHPAD_MOCK=1 LAUNCHPAD_PROJECT_ID=demo-proj
  assert_exit_zero "gcp mock: succeeds"
  assert_eq "$(calls gcloud)" "" "gcp mock: no gcloud calls"
  assert_eq "$(payload_field "['mock']")" "True" "gcp mock: callback mock=true"
  local number; number="$(payload_field "['identity']['project_number']")"
  case "$number" in [1-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]) pass "gcp mock: 12-digit project number" ;; *) fail "gcp mock: project number '$number' is not 12 digits" ;; esac
  run_gcp LAUNCHPAD_MOCK=1 LAUNCHPAD_PROJECT_ID=demo-proj
  assert_eq "$(payload_field "['identity']['project_number']")" "$number" "gcp mock: project number is stable per project"
  rm -f "$STATE_DIR/curl.log"
  SCRIPT_ARGS="--dry-run" run_gcp
  assert_exit_zero "gcp dry run: succeeds"
  assert_not_contains "$(calls gcloud)" "services enable" "gcp dry run: enables nothing"
  assert_not_contains "$(calls gcloud)" "add-iam-policy-binding" "gcp dry run: grants nothing"
  assert_contains "$LAST_LOG" "would run: gcloud projects add-iam-policy-binding" "gcp dry run: shows the grants"
  [ -f "$STATE_DIR/curl.log" ] && fail "gcp dry run: no callback" || pass "gcp dry run: no callback"
  teardown
}

test_gcp_callback_failure_is_explained() {
  setup
  run_gcp FAKE_CURL_CODE=409 FAKE_CURL_BODY='{"error":"This infrastructure was created in demo mode and never existed in AWS.","code":"demo_infrastructure"}'
  assert_exit_nonzero "gcp: rejected callback fails"
  assert_contains "$LAST_LOG" "created in demo mode" "gcp: shows the server's reason"
  assert_not_contains "$LAST_LOG" "Launchpad is connected" "gcp: no success banner"
  teardown
}

azure_secret_seen_outside_callback() {
  grep -rlF 'S3cr3t+Value' "$STATE_DIR/last-run.log" "$STATE_DIR/az/calls.log" "$STATE_DIR/tmp" 2>/dev/null || true
}

test_azure_fresh_run() {
  setup
  run_azure
  assert_exit_zero "azure: fresh run succeeds"
  [ -f "$STATE_DIR/az/group" ] && pass "azure: creates the resource group" || fail "azure: resource group missing"
  local scope="/subscriptions/11111111-2222-3333-4444-555555555555/resourceGroups/launchpad-demo"
  assert_eq "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["AssignableScopes"])' "$STATE_DIR/az/role.json")" \
    "['$scope']" "azure: role assignable only to the resource group"
  assert_eq "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["Name"])' "$STATE_DIR/az/role.json")" \
    "Launchpad Deployer launchpad-demo 11111111" "azure: role name scoped to group and subscription"
  assert_eq "$(python3 -c 'import json,sys; print(" ".join(a for a in json.load(open(sys.argv[1]))["Actions"] if a.startswith("Microsoft.Authorization")))' "$STATE_DIR/az/role.json")" \
    "Microsoft.Authorization/roleAssignments/delete Microsoft.Authorization/roleAssignments/read Microsoft.Authorization/roleAssignments/write" \
    "azure: the only Authorization actions are role assignments"
  assert_contains "$(cat "$STATE_DIR/az/assignment-condition")" "GuidEquals {7f951dda-4ed3-4680-a7ca-43fe172d538d, 4d97b98b-1d4f-4787-a291-c67834d212e7}" \
    "azure: Launchpad's assignment may assign only AcrPull and Network Contributor"
  assert_eq "$(cat "$STATE_DIR/az/assignment-condition-version")" "2.0" "azure: ABAC condition version 2.0"
  assert_contains "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["DataActions"])' "$STATE_DIR/az/role.json")" \
    "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/*" "azure: Terraform state data access"
  assert_contains "$(cat "$STATE_DIR/az/role.json")" "Microsoft.ContainerService/managedClusters/*" "azure aks: AKS actions present"
  assert_eq "$(cat "$STATE_DIR/az/assignment")" "$scope" "azure: role assigned at the resource group"
  assert_eq "$(payload_field "['identity']['client_id']")" "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" "azure: callback client id"
  assert_eq "$(payload_field "['identity']['resource_group']")" "launchpad-demo" "azure: callback resource group"
  assert_eq "$(payload_field "['account_id']")" "11111111-2222-3333-4444-555555555555" "azure: account_id is the subscription"
  assert_eq "$(payload_field "['credentials']['client_secret']")" "S3cr3t+Value/1=" "azure: secret only in callback credentials"
  assert_not_contains "$(payload_field "['identity']")" "S3cr3t" "azure: secret not in identity"
  assert_eq "$(azure_secret_seen_outside_callback)" "" "azure: secret never in output, CLI args or leftover files"
  assert_eq "$(ls -A "$STATE_DIR/tmp")" "" "azure: private work dir removed"
  teardown
}

test_azure_rerun_converges_and_rotates_the_secret() {
  setup
  run_azure
  : > "$STATE_DIR/az/calls.log"
  run_azure
  assert_exit_zero "azure: rerun succeeds"
  assert_eq "$(cat "$STATE_DIR/az/role-ops")" "$(printf 'create\nupdate')" "azure: rerun updates the role in place"
  assert_not_contains "$(calls az)" "ad app create" "azure: rerun creates no second app"
  assert_not_contains "$(calls az)" "role assignment create" "azure: rerun assigns nothing twice"
  assert_eq "$(cat "$STATE_DIR/az/creds/deleted")" "key-1" "azure: previous Launchpad secret revoked"
  assert_eq "$(payload_field "['credentials']['client_secret']")" "S3cr3t+Value/2=" "azure: new secret sent"
  teardown
}

test_azure_waits_for_propagation() {
  setup
  run_azure FAKE_AZ_PROPAGATION_FAILS=2
  assert_exit_zero "azure: succeeds after propagation delay"
  assert_contains "$LAST_LOG" "still propagating" "azure: explains the wait"
  teardown
}

test_azure_preflight_failures_change_nothing() {
  setup
  run_azure FAKE_AZ_LOGGED_OUT=1
  assert_exit_nonzero "azure: signed-out az fails"
  assert_contains "$LAST_LOG" "az login" "azure: tells you to sign in"
  run_azure LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID=99999999-0000-0000-0000-000000000000
  assert_exit_nonzero "azure: wrong subscription fails"
  assert_contains "$LAST_LOG" "Nothing was changed" "azure: says nothing changed"
  run_azure LAUNCHPAD_RESOURCE_GROUP='bad name;rm'
  assert_exit_nonzero "azure: invalid resource group name fails"
  assert_not_contains "$(calls az)" "group create" "azure: preflight failures create nothing"
  assert_not_contains "$(calls az)" "credential reset" "azure: preflight failures mint no secret"
  teardown
}

test_azure_permission_denied_is_readable() {
  setup
  run_azure FAKE_AZ_DENY="role definition create"
  assert_exit_nonzero "azure: authorization failure fails"
  assert_contains "$LAST_LOG" "You need Owner" "azure: explains the missing permission"
  teardown
}

test_azure_mock_dry_run_and_refresh() {
  setup
  run_azure LAUNCHPAD_MOCK=1 LAUNCHPAD_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555
  assert_exit_zero "azure mock: succeeds"
  assert_eq "$(calls az)" "" "azure mock: no az calls"
  assert_eq "$(payload_field "['mock']")" "True" "azure mock: callback mock=true"
  assert_not_contains "$(tail -1 "$STATE_DIR/curl.log")" "credentials" "azure mock: no credentials sent"
  local mock_client; mock_client="$(payload_field "['identity']['client_id']")"
  [[ "$mock_client" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-8[0-9a-f]{3}-[0-9a-f]{12}$ ]] \
    && pass "azure mock: client id is a UUID" || fail "azure mock: client id '$mock_client' is not a UUID"
  assert_not_contains "$mock_client" "$INFRA_ID" "azure mock: client id is not the infrastructure id"
  assert_contains "$LAST_LOG" "$mock_client" "azure mock: prints the made-up client id"
  rm -f "$STATE_DIR/curl.log"
  SCRIPT_ARGS="--dry-run" run_azure
  assert_exit_zero "azure dry run: succeeds"
  assert_not_contains "$(calls az)" "group create" "azure dry run: creates nothing"
  assert_not_contains "$(calls az)" "credential reset" "azure dry run: mints no secret"
  [ -f "$STATE_DIR/curl.log" ] && fail "azure dry run: no callback" || pass "azure dry run: no callback"
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_API_KEY=lp_key LAUNCHPAD_RESOURCE_GROUP=launchpad-demo
  assert_exit_zero "azure refresh: succeeds"
  assert_not_contains "$(calls az)" "credential reset" "azure refresh: mints no secret"
  assert_eq "$(payload_field "['script']")" "create_azure_service_principal.sh" "azure refresh: policy-refresh payload"
  teardown
}

test_azure_container_apps_role() {
  setup
  run_azure LAUNCHPAD_COMPUTE_TYPE=container_apps
  assert_contains "$(cat "$STATE_DIR/az/role.json")" "Microsoft.App/containerApps/*" "azure container_apps: Container Apps actions"
  assert_not_contains "$(cat "$STATE_DIR/az/role.json")" "Microsoft.ContainerService/managedClusters/*" "azure container_apps: no AKS write actions"
  assert_contains "$(cat "$STATE_DIR/az/role.json")" "Microsoft.ContainerService/managedClusters/read" "azure container_apps: AKS read action for discovery"
  teardown
}

# The exports the dashboard's generated command sets (launchpad-frontend/lib/onboarding-scripts.ts).
test_dashboard_shaped_commands() {
  setup
  run_gcp LAUNCHPAD_PROVIDER=gcp LAUNCHPAD_GCP_PROJECT_ID=demo-proj LAUNCHPAD_REGION=us-central1 FAKE_GCLOUD_PROJECT=demo-proj
  assert_exit_zero "dashboard gcp command: succeeds"
  assert_eq "$(payload_field "['account_id']")" "demo-proj" "dashboard gcp command: reports the dashboard's project"
  run_gcp LAUNCHPAD_GCP_PROJECT_ID=other-proj
  assert_exit_nonzero "dashboard gcp command: an unreachable project fails"
  assert_contains "$LAST_LOG" "Cannot read project 'other-proj'" "dashboard gcp command: names the project"
  run_gcp LAUNCHPAD_MOCK=1 LAUNCHPAD_GCP_PROJECT_ID=demo-proj
  assert_exit_zero "dashboard gcp demo command: succeeds with only the dashboard's exports"
  assert_eq "$(payload_field "['mock']")" "True" "dashboard gcp demo command: mock=true"

  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_COMPUTE_TYPE=container_apps LAUNCHPAD_PROVIDER=azure \
    LAUNCHPAD_AZURE_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555 LAUNCHPAD_REGION=westeurope
  assert_exit_zero "dashboard azure command: succeeds"
  assert_eq "$(payload_field "['identity']['resource_group']")" "launchpad-112233445566" \
    "dashboard azure command: one resource group per infrastructure by default"
  assert_contains "$(calls az)" "account set --subscription 11111111-2222-3333-4444-555555555555" \
    "dashboard azure command: selects the dashboard's subscription"
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_MOCK=1 \
    LAUNCHPAD_AZURE_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555
  assert_exit_zero "dashboard azure demo command: succeeds with only the dashboard's exports"
  assert_eq "$(payload_field "['account_id']")" "11111111-2222-3333-4444-555555555555" "dashboard azure demo command: subscription"
  teardown
}

test_truncated_download_runs_nothing() {
  setup
  local script
  for script in "$GCP_SH" "$AZURE_SH"; do
    # Cut halfway through main(), whose body holds every cloud call.
    local start end
    start="$(grep -n '^main() {' "$script" | cut -d: -f1)"
    end="$(awk -v s="$start" 'NR > s && /^}$/ { print NR; exit }' "$script")"
    head -n "$(( (start + end) / 2 ))" "$script" > "$STATE_DIR/cut.sh"
    run_script "$STATE_DIR/cut.sh" LAUNCHPAD_MOCK=1 LAUNCHPAD_PROJECT_ID=demo-proj \
      LAUNCHPAD_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555
    assert_exit_nonzero "$(basename "$script"): cut-off download fails"
    assert_not_contains "$LAST_LOG" "Launchpad:" "$(basename "$script"): cut-off download runs nothing"
  done
  teardown
}

test_azure_refuses_an_app_it_does_not_own() {
  setup
  run_azure FAKE_AZ_FOREIGN_APP=1
  assert_exit_nonzero "azure: an existing app owned by someone else is refused"
  assert_contains "$LAST_LOG" "not one of its owners" "azure: foreign app refusal is explained"
  assert_not_contains "$(calls az)" "role assignment create" "azure: foreign app gets no role"
  assert_not_contains "$(calls az)" "credential reset" "azure: foreign app gets no secret"
  [ -f "$STATE_DIR/curl.log" ] && fail "azure: foreign app, no callback" || pass "azure: foreign app, no callback"
  teardown
  setup
  run_azure FAKE_AZ_DUPLICATE_APP=1
  assert_exit_nonzero "azure: duplicate display names are refused"
  assert_not_contains "$(calls az)" "role assignment create" "azure: duplicate app gets no role"
  teardown
}

test_refresh_api_key_never_on_the_curl_command_line() {
  local script
  for script in "$GCP_SH" "$AZURE_SH"; do
    setup
    run_script "$script" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
      LAUNCHPAD_API_KEY=lp_secretkey123 LAUNCHPAD_RESOURCE_GROUP=launchpad-demo \
      LAUNCHPAD_COMPUTE_TYPE="$([ "$script" = "$GCP_SH" ] && echo gke_autopilot || echo aks)"
    assert_exit_zero "$(basename "$script") refresh: succeeds"
    assert_not_contains "$(cat "$STATE_DIR/curl-argv.log" 2>/dev/null)" "lp_secretkey123" \
      "$(basename "$script") refresh: API key not in curl argv"
    assert_contains "$(cat "$STATE_DIR/curl-headers.log" 2>/dev/null)" "X-API-Key: lp_secretkey123" \
      "$(basename "$script") refresh: API key sent as a header"
    assert_eq "$(ls -A "$STATE_DIR/tmp")" "" "$(basename "$script") refresh: header file removed"
    teardown
  done
}

test_callback_url_http_only_for_exact_localhost() {
  local script url
  for script in "$GCP_SH" "$AZURE_SH"; do
    for url in "http://localhost.evil.example/cb" "http://localhost@evil.example/cb" \
               "http://127.0.0.1.evil.example/cb" "http://localhost:80@evil.example/" "http://example.com/cb"; do
      setup
      run_script "$script" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$url" \
        LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_RESOURCE_GROUP=launchpad-demo LAUNCHPAD_COMPUTE_TYPE=aks
      assert_exit_nonzero "$(basename "$script"): refuses callback $url"
      [ -f "$STATE_DIR/curl.log" ] && fail "$(basename "$script"): nothing sent to $url" \
        || pass "$(basename "$script"): nothing sent to $url"
      teardown
    done
    setup
    run_script "$script" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="http://localhost:8000/api/cb" \
      LAUNCHPAD_MOCK=1 LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_PROJECT_ID=demo-proj \
      LAUNCHPAD_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555 LAUNCHPAD_RESOURCE_GROUP=launchpad-demo
    assert_exit_zero "$(basename "$script"): http://localhost:port still allowed"
    teardown
  done
}

PLATFORM_APP="abcdabcd-1234-4321-8888-0123456789ab"
run_azure_consent() {
  run_azure LAUNCHPAD_AZURE_TRUST_MODE=consent LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID="$PLATFORM_APP" "$@"
}

test_azure_consent_mode_creates_no_app_and_no_secret() {
  setup
  run_azure_consent
  assert_exit_zero "azure consent: run succeeds"
  assert_not_contains "$(calls az)" "ad app create" "azure consent: no app registration created"
  assert_not_contains "$(calls az)" "credential" "azure consent: no secret created or touched"
  assert_contains "$(calls az)" "ad sp create --id $PLATFORM_APP" "azure consent: service principal for Launchpad's app"
  assert_contains "$(calls az)" "--operation Merge" "azure consent: tag merged, other tags kept"
  assert_eq "$(cat "$STATE_DIR/az/assignment")" "/subscriptions/11111111-2222-3333-4444-555555555555/resourceGroups/launchpad-demo" \
    "azure consent: role assigned at the resource group"
  assert_eq "$(payload_field "['identity']['client_id']")" "$PLATFORM_APP" "azure consent: callback names Launchpad's app"
  assert_eq "$(payload_field "['identity']['trust_mode']")" "consent" "azure consent: callback trust mode"
  assert_eq "$(payload_field "['identity']['service_principal_id']")" "99999999-8888-7777-6666-555555555555" \
    "azure consent: callback service principal"
  assert_eq "$(payload_field ".get('credentials')")" "None" "azure consent: callback carries no credentials"
  assert_eq "$(grep launchpad-infra- "$STATE_DIR/az/tags")" "launchpad-infra-$INFRA_ID=consent" "azure consent: resource group tagged for this infrastructure"
  assert_eq "$(sort -u "$STATE_DIR/az/tag-scopes")" "/subscriptions/11111111-2222-3333-4444-555555555555/resourceGroups/launchpad-demo" \
    "azure consent: tag merged on the resource group only"
  assert_contains "$LAST_LOG" "az role assignment delete --assignee $PLATFORM_APP" "azure consent: undo is the role assignment"
  assert_not_contains "$LAST_LOG" "az ad app delete" "azure consent: no stray app to point at"
  teardown
}

test_azure_consent_mode_adopts_the_consented_principal() {
  setup
  run_azure_consent FAKE_AZ_CONSENTED=1
  assert_exit_zero "azure consent: run after admin consent succeeds"
  assert_not_contains "$(calls az)" "ad sp create" "azure consent: existing principal reused, not created"
  run_azure_consent FAKE_AZ_CONSENTED=1
  assert_eq "$(calls az | grep -c 'role assignment create')" "1" "azure consent: rerun assigns nothing twice"
  teardown
}

test_azure_consent_mode_needs_the_platform_app_id() {
  setup
  run_azure LAUNCHPAD_AZURE_TRUST_MODE=consent
  assert_exit_nonzero "azure consent: missing app id fails"
  assert_contains "$LAST_LOG" "LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID" "azure consent: names the missing variable"
  assert_eq "$(calls az)" "" "azure consent: nothing ran"
  run_azure LAUNCHPAD_AZURE_TRUST_MODE=federated
  assert_exit_nonzero "azure: unknown trust mode fails"
  teardown
}

test_azure_consent_dry_run_and_mock() {
  setup
  SCRIPT_ARGS=--dry-run run_azure_consent
  assert_exit_zero "azure consent dry run: succeeds"
  assert_contains "$LAST_LOG" "would run: az ad sp create --id $PLATFORM_APP" "azure consent dry run: shows the principal"
  assert_eq "$(cat "$STATE_DIR/curl.log" 2>/dev/null)" "" "azure consent dry run: no callback"
  SCRIPT_ARGS=--mock run_azure_consent LAUNCHPAD_AZURE_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555
  assert_exit_zero "azure consent mock: succeeds"
  assert_eq "$(payload_field "['identity']['client_id']")" "$PLATFORM_APP" "azure consent mock: reports Launchpad's app"
  teardown
}

test_azure_consent_refresh_switches_an_existing_connection() {
  setup
  run_azure
  assert_exit_zero "azure: legacy connection set up"
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_API_KEY=lp_key LAUNCHPAD_RESOURCE_GROUP=launchpad-demo LAUNCHPAD_COMPUTE_TYPE=aks \
    LAUNCHPAD_AZURE_TRUST_MODE=consent LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID="$PLATFORM_APP"
  assert_exit_zero "azure consent refresh: succeeds"
  assert_eq "$(payload_field "['trust_mode']")" "consent" "azure consent refresh: asks for the switch"
  assert_eq "$(payload_field "['tenant_id']")" "22222222-3333-4444-5555-666666666666" "azure consent refresh: reports the tenant"
  assert_contains "$LAST_LOG" "az ad app delete --id aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" \
    "azure consent refresh: points at the old app registration"
  [ "$(grep -c 'ad app delete' "$STATE_DIR/az/calls.log")" = 0 ] && pass "azure consent refresh: deletes nothing itself" \
    || fail "azure consent refresh: deleted an app"
  teardown
}

# Two infrastructures of different compute types in one project share launchpad-deployer: the
# second run must keep the first one's roles (issue #298).
test_gcp_second_compute_type_keeps_the_first_ones_roles() {
  setup
  run_gcp LAUNCHPAD_COMPUTE_TYPE=cloud_run
  run_gcp LAUNCHPAD_COMPUTE_TYPE=gke_autopilot
  assert_exit_zero "gcp union: second compute type succeeds"
  assert_eq "$(cut -f1 "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER" | sort)" \
    "$( (policy_roles deployer_project_roles cloud_run; policy_roles deployer_project_roles gke_autopilot) | sort -u)" \
    "gcp union: deployer holds both compute types' roles"
  assert_eq "$(cut -f1 "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_RUNTIME" | sort)" \
    "$( (policy_roles runtime_project_roles cloud_run; policy_roles runtime_project_roles gke_autopilot) | sort -u)" \
    "gcp union: runtime holds both compute types' roles"
  assert_contains "$(cat "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER")" "launchpad:compute-types=cloud_run+gke_autopilot" \
    "gcp union: served types recorded on the deployer"
  run_gcp LAUNCHPAD_COMPUTE_TYPE=cloud_run
  assert_contains "$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "roles/container.admin" \
    "gcp union: a later cloud_run refresh keeps the GKE roles"
  teardown
}

test_gcp_union_detects_types_from_roles_without_a_record() {
  setup
  run_gcp LAUNCHPAD_COMPUTE_TYPE=gke_autopilot
  : > "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER"
  run_gcp LAUNCHPAD_COMPUTE_TYPE=cloud_run
  assert_contains "$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "roles/container.admin" \
    "gcp union: an unrecorded deployer keeps the compute roles it already holds"
  assert_contains "$(cat "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER")" "cloud_run+gke_autopilot" \
    "gcp union: the inferred types are recorded"
  teardown
}

test_azure_second_compute_type_keeps_the_first_ones_actions() {
  setup
  run_azure LAUNCHPAD_COMPUTE_TYPE=aks
  run_azure LAUNCHPAD_COMPUTE_TYPE=container_apps
  assert_exit_zero "azure union: second compute type succeeds"
  local role; role="$(cat "$STATE_DIR/az/role.json")"
  assert_contains "$role" "Microsoft.ContainerService/managedClusters/*" "azure union: AKS actions kept"
  assert_contains "$role" "Microsoft.App/containerApps/*" "azure union: Container Apps actions added"
  assert_eq "$(python3 -c 'import json,sys; a=json.load(open(sys.argv[1]))["Actions"]; print(a == sorted(set(a)))' "$STATE_DIR/az/role.json")" \
    "True" "azure union: role is valid JSON with sorted unique actions"
  assert_contains "$(cat "$STATE_DIR/az/rg-tags")" "launchpad-compute-types=aks+container_apps" "azure union: served types tagged"
  rm "$STATE_DIR/az/rg-tags"
  run_azure LAUNCHPAD_COMPUTE_TYPE=azure_vm
  role="$(cat "$STATE_DIR/az/role.json")"
  assert_contains "$role" "Microsoft.ContainerService/managedClusters/*" "azure union: untagged role keeps AKS actions"
  assert_contains "$role" "Microsoft.App/managedEnvironments/*" "azure union: untagged role keeps Container Apps actions"
  assert_contains "$role" "Microsoft.Compute/virtualMachines/*" "azure union: VM actions added"
  teardown
}


# gce reaches only lp-* VMs, disks and firewall rules: a project custom role bound with an IAM
# condition instead of project-wide instanceAdmin/securityAdmin (issue #297).
test_gcp_gce_uses_a_conditioned_custom_role() {
  setup
  local custom="projects/demo-proj/roles/launchpadGceDeployer" deployer
  mkdir -p "$STATE_DIR/gcloud/roles"
  echo "roles/compute.instanceAdmin.v1" > "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER"
  echo "roles/compute.securityAdmin" >> "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER"
  run_gcp LAUNCHPAD_COMPUTE_TYPE=gce
  assert_exit_zero "gcp gce: succeeds"
  deployer="$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")"
  assert_not_contains "$deployer" "roles/compute.instanceAdmin.v1" "gcp gce: project-wide instanceAdmin removed"
  assert_not_contains "$deployer" "roles/compute.securityAdmin" "gcp gce: project-wide securityAdmin removed"
  assert_contains "$deployer" "$custom"$'\t'"launchpad-named-compute-v3" "gcp gce: custom role bound with the condition"
  assert_eq "$(cat "$STATE_DIR/gcloud/custom-role-ops")" "create launchpadGceDeployer" "gcp gce: custom role created"
  local perms; perms="$(cat "$STATE_DIR/gcloud/custom-role-launchpadGceDeployer")"
  assert_contains "$perms" "compute.instances.create" "gcp gce: can create the VM"
  assert_contains "$perms" "compute.firewalls.create" "gcp gce: can create the firewall rule"
  for denied in snapshots images.create setCommonInstanceMetadata setIamPolicy osAdminLogin; do
    assert_not_contains "$perms" "$denied" "gcp gce: custom role has no $denied"
  done
  local cond; cond="$(cat "$STATE_DIR/gcloud/condition-projects_demo-proj_roles_launchpadGceDeployer.json")"
  assert_contains "$cond" "resource.name.extract('/instances/{name}').startsWith('lp-')" "gcp gce: condition limits VM names"
  assert_contains "$cond" "resource.type != 'compute.googleapis.com/Firewall'" "gcp gce: other resource types pass the condition"

  : > "$STATE_DIR/gcloud/calls.log"
  run_gcp LAUNCHPAD_COMPUTE_TYPE=gce
  assert_exit_zero "gcp gce: rerun succeeds"
  assert_not_contains "$(calls gcloud)" "projects add-iam-policy-binding" "gcp gce: rerun adds no binding"
  assert_contains "$(calls gcloud)" "iam roles update launchpadGceDeployer" "gcp gce: rerun converges the custom role"

  sed -i "s|launchpad-named-compute-v3|launchpad-named-compute-v2|" "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER"
  run_gcp LAUNCHPAD_COMPUTE_TYPE=gce
  assert_eq "$(grep -c "$custom" "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "1" \
    "gcp gce: a binding with an outdated condition is replaced, not duplicated"
  assert_contains "$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "launchpad-named-compute-v3" \
    "gcp gce: replaced binding carries the current condition"

  run_gcp LAUNCHPAD_COMPUTE_TYPE=cloud_run
  deployer="$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")"
  assert_contains "$deployer" "$custom" "gcp gce: a cloud_run infra in the same project keeps the gce grant"
  assert_contains "$deployer" "roles/run.admin" "gcp gce: and gains cloud_run's"
  teardown
}

test_gcp_cloud_run_creates_no_custom_role() {
  setup
  run_gcp LAUNCHPAD_COMPUTE_TYPE=cloud_run
  assert_not_contains "$(calls gcloud)" "iam roles" "gcp cloud_run: no custom role"
  assert_eq "$(calls gcloud | grep -o 'condition-[a-z_]*\.json' | sort -u)" "condition-launchpad_secrets.json" \
    "gcp cloud_run: the only conditional binding is the lp-* secrets one"
  assert_eq "$(grep -c 'secretmanager' "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_DEPLOYER")" "1" "gcp: deployer gets Secret Manager once"
  assert_contains "$(cat "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_RUNTIME")" "roles/secretmanager.secretAccessor	launchpad-secrets-v6" \
    "gcp: runtime reads secrets only under the lp-* condition"
  assert_contains "$(cat "$STATE_DIR/gcloud/condition-roles_secretmanager.admin.json")" "startsWith('lp-')" "gcp: secrets condition pins lp-*"
  teardown
}


ISSUER="https://launchpad.example"
run_azure_keyless() {
  run_azure LAUNCHPAD_AZURE_TRUST_MODE=web_identity LAUNCHPAD_OIDC_ISSUER="$ISSUER" "$@"
}

test_azure_keyless_mode_creates_a_federated_credential_and_no_secret() {
  setup
  run_azure_keyless
  assert_exit_zero "azure keyless: run succeeds"
  assert_contains "$(calls az)" "ad app create" "azure keyless: app registration created"
  assert_not_contains "$(calls az)" "credential reset" "azure keyless: no client secret minted"
  assert_eq "$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["name"], d["issuer"], d["subject"], d["audiences"])' "$STATE_DIR/az/fic.json")" \
    "launchpad-infra-$INFRA_ID $ISSUER infra:$INFRA_ID ['api://AzureADTokenExchange']" \
    "azure keyless: credential trusts exactly the issuer, this infrastructure's subject and the exchange audience"
  assert_eq "$(payload_field "['identity']['trust_mode']")" "web_identity" "azure keyless: callback trust mode"
  assert_eq "$(payload_field "['identity']['client_id']")" "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" "azure keyless: callback names the customer's app"
  assert_eq "$(payload_field ".get('credentials')")" "None" "azure keyless: callback carries no credentials"
  [ -f "$STATE_DIR/az/assignment" ] && pass "azure keyless: role assigned" || fail "azure keyless: no role assignment"
  teardown
}

test_azure_keyless_rerun_converges_and_corrects_drift() {
  setup
  run_azure_keyless
  run_azure_keyless
  assert_exit_zero "azure keyless: rerun succeeds"
  assert_eq "$(cat "$STATE_DIR/az/fic-ops")" "create" "azure keyless: rerun leaves a matching credential alone"
  printf '%s\t%s\t%s\n' "https://evil.example" "infra:$INFRA_ID" "api://AzureADTokenExchange" > "$STATE_DIR/az/fic"
  run_azure_keyless
  assert_eq "$(tail -1 "$STATE_DIR/az/fic-ops")" "update" "azure keyless: a drifted credential is corrected"
  assert_contains "$(cut -f1 "$STATE_DIR/az/fic")" "$ISSUER" "azure keyless: issuer restored"
  teardown
}

test_azure_keyless_refresh_switches_and_deletes_the_old_secret() {
  setup
  run_azure
  assert_exit_zero "azure: legacy secret connection set up"
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_API_KEY=lp_key LAUNCHPAD_RESOURCE_GROUP=launchpad-demo LAUNCHPAD_COMPUTE_TYPE=aks \
    LAUNCHPAD_AZURE_TRUST_MODE=web_identity LAUNCHPAD_OIDC_ISSUER="$ISSUER" \
    FAKE_CURL_BODY='{"status":"recorded","trust_mode":"web_identity"}'
  assert_exit_zero "azure keyless refresh: succeeds"
  assert_eq "$(payload_field "['trust_mode']")" "web_identity" "azure keyless refresh: asks for the switch"
  assert_eq "$(payload_field "['client_id']")" "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" "azure keyless refresh: names the app"
  assert_eq "$(cat "$STATE_DIR/az/creds/deleted")" "key-1" "azure keyless refresh: the old secret is deleted after Launchpad accepts"
  teardown
}

test_azure_keyless_keeps_the_secret_when_launchpad_refuses() {
  setup
  run_azure
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_API_KEY=lp_key LAUNCHPAD_RESOURCE_GROUP=launchpad-demo LAUNCHPAD_COMPUTE_TYPE=aks \
    LAUNCHPAD_AZURE_TRUST_MODE=web_identity LAUNCHPAD_OIDC_ISSUER="$ISSUER" \
    FAKE_CURL_CODE=409 FAKE_CURL_BODY='{"error":"sign-in failed","code":"federation_pending"}'
  assert_exit_nonzero "azure keyless refresh: a refused switch fails"
  assert_contains "$LAST_LOG" "federated credential" "azure keyless refresh: explains the propagation wait"
  [ -f "$STATE_DIR/az/creds/deleted" ] && fail "azure keyless refresh: deleted the secret before Launchpad accepted" \
    || pass "azure keyless refresh: the secret survives a refused switch"
  teardown
}

test_azure_keyless_needs_the_issuer_and_the_infrastructure() {
  setup
  run_azure LAUNCHPAD_AZURE_TRUST_MODE=web_identity
  assert_exit_nonzero "azure keyless: missing issuer fails"
  assert_contains "$LAST_LOG" "LAUNCHPAD_OIDC_ISSUER" "azure keyless: names the missing issuer"
  run_azure LAUNCHPAD_AZURE_TRUST_MODE=web_identity LAUNCHPAD_OIDC_ISSUER="http://launchpad.example"
  assert_exit_nonzero "azure keyless: a non-https issuer fails"
  assert_eq "$(calls az)" "" "azure keyless: nothing ran"
  teardown
}

test_azure_keyless_dry_run_and_mock() {
  setup
  SCRIPT_ARGS=--dry-run run_azure_keyless
  assert_exit_zero "azure keyless dry run: succeeds"
  assert_contains "$LAST_LOG" "would run: az ad app federated-credential create" "azure keyless dry run: shows the credential"
  assert_eq "$(cat "$STATE_DIR/curl.log" 2>/dev/null)" "" "azure keyless dry run: no callback"
  SCRIPT_ARGS=--mock run_azure_keyless LAUNCHPAD_AZURE_SUBSCRIPTION_ID=11111111-2222-3333-4444-555555555555
  assert_exit_zero "azure keyless mock: succeeds"
  assert_eq "$(payload_field "['identity']['trust_mode']")" "web_identity" "azure keyless mock: reports keyless"
  teardown
}


run_gcp_keyless() {
  run_gcp LAUNCHPAD_OIDC_ISSUER="$ISSUER" LAUNCHPAD_REGION=us-central1 "$@"
}
gcp_provider_id() { printf '%s' "$INFRA_ID" | sha256sum | cut -c1-24 | sed 's/^/lp-/'; }
gcp_bucket() { printf '%s' "demo-proj" | sha256sum | cut -c1-20 | sed 's/^/lp-tfstate-/'; }

test_gcp_keyless_sets_up_pool_provider_binding_and_bucket() {
  setup
  run_gcp_keyless
  assert_exit_zero "gcp keyless: run succeeds"
  local pid; pid="$(gcp_provider_id)"
  assert_eq "$(cat "$STATE_DIR/gcloud/pool")" "ACTIVE" "gcp keyless: pool created"
  assert_eq "$(cat "$STATE_DIR/gcloud/providers/$pid")" "ACTIVE" "gcp keyless: provider named from the full infrastructure id hash"
  local args; args="$(cat "$STATE_DIR/gcloud/providers/$pid.args")"
  assert_contains "$args" "--issuer-uri $ISSUER" "gcp keyless: provider trusts Launchpad's issuer"
  assert_contains "$args" "--attribute-condition assertion.sub == 'infra:$INFRA_ID'" "gcp keyless: condition pins this infrastructure"
  assert_contains "$args" "--attribute-mapping google.subject=assertion.sub" "gcp keyless: subject mapping"
  assert_contains "$args" "--allowed-audiences //iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/launchpad/providers/$pid" \
    "gcp keyless: audience is the provider's own name"
  assert_contains "$(cat "$STATE_DIR/gcloud/sa-bindings")" \
    "$GCP_DEPLOYER principal://iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/launchpad/subject/infra:$INFRA_ID roles/iam.workloadIdentityUser" \
    "gcp keyless: only this subject may impersonate the deployer"
  assert_not_contains "$(cat "$STATE_DIR/gcloud/sa-bindings")" "principalSet://" "gcp keyless: never a whole-pool binding"
  assert_contains "$(cat "$STATE_DIR/gcloud/buckets/$(gcp_bucket)")" "gs://$(gcp_bucket) --project demo-proj --location us-central1 --uniform-bucket-level-access --public-access-prevention" \
    "gcp keyless: private state bucket in the region"
  assert_contains "$(cat "$STATE_DIR/gcloud/bucket-updates")" "--versioning" "gcp keyless: state bucket versioned"
  assert_eq "$(grep "^gs://$(gcp_bucket) " "$STATE_DIR/gcloud/bucket-bindings" | cut -d' ' -f2,3 | sort | tr '\n' ' ')" \
    "serviceAccount:$GCP_DEPLOYER roles/storage.legacyBucketReader serviceAccount:$GCP_DEPLOYER roles/storage.objectAdmin " \
    "gcp keyless: deployer gets only object access on the state bucket"
  assert_eq "$(payload_field "['identity']['trust_mode']")" "web_identity" "gcp keyless: callback trust mode"
  assert_eq "$(payload_field "['identity']['workload_identity_provider']")" \
    "projects/123456789012/locations/global/workloadIdentityPools/launchpad/providers/$pid" "gcp keyless: callback provider name"
  assert_eq "$(payload_field "['identity']['state_bucket']")" "$(gcp_bucket)" "gcp keyless: callback state bucket"
  assert_contains "$(calls gcloud)" "services enable" "gcp keyless: APIs enabled"
  assert_contains "$(calls gcloud | grep 'services enable')" "sts.googleapis.com" "gcp keyless: STS API enabled"
  teardown
}

gcp_build_bucket() { printf '%s' "demo-proj" | sha256sum | cut -c1-20 | sed 's/^/lp-build-/'; }

test_gcp_builder_account_and_source_bucket() {
  setup
  run_gcp
  assert_exit_zero "gcp builds: run succeeds"
  [ -f "$STATE_DIR/gcloud/sa/$GCP_BUILDER" ] && pass "gcp builds: builder account created" || fail "gcp builds: no builder account"
  assert_eq "$(sort "$STATE_DIR/gcloud/roles/serviceAccount:$GCP_BUILDER")" "roles/logging.logWriter" "gcp builds: builder only writes logs at project scope"
  assert_eq "$(grep "^gs://$(gcp_build_bucket) " "$STATE_DIR/gcloud/bucket-bindings" | cut -d' ' -f2,3 | sort | tr '\n' ' ')" \
    "serviceAccount:$GCP_BUILDER roles/storage.objectViewer serviceAccount:$GCP_DEPLOYER roles/storage.objectCreator " \
    "gcp builds: deployer uploads, builder reads, nothing more"
  assert_contains "$(cat "$STATE_DIR/gcloud/bucket-updates")" "gs://$(gcp_build_bucket) --lifecycle-file" "gcp builds: source objects expire"
  assert_contains "$(calls gcloud | grep 'services enable')" "cloudbuild.googleapis.com" "gcp builds: Cloud Build API enabled"
  teardown
}

test_gcp_keyless_matches_the_server_side_names() {
  local names
  names="$(python3 - "$REPO_ROOT" "$INFRA_ID" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("p", sys.argv[1] + "/deployment-services/infrastructure-service/api/cloud_providers/gcp/policy_data.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
print(m.provider_id(sys.argv[2]), m.state_bucket("demo-proj"), m.build_bucket("demo-proj"))
PY
)"
  assert_eq "$names" "$(gcp_provider_id) $(gcp_bucket) $(gcp_build_bucket)" "gcp keyless: script and server derive the same provider and buckets"
}

test_gcp_keyless_rerun_converges_and_restores_soft_deleted() {
  setup
  run_gcp_keyless
  run_gcp_keyless
  assert_exit_zero "gcp keyless: rerun succeeds"
  assert_eq "$(cat "$STATE_DIR/gcloud/pool-ops")" "create" "gcp keyless: pool not recreated"
  assert_eq "$(tr '\n' ' ' < "$STATE_DIR/gcloud/provider-ops")" "create $(gcp_provider_id) update $(gcp_provider_id) " \
    "gcp keyless: rerun converges the provider in place"
  echo DELETED > "$STATE_DIR/gcloud/pool"
  echo DELETED > "$STATE_DIR/gcloud/providers/$(gcp_provider_id)"
  run_gcp_keyless
  assert_exit_zero "gcp keyless: run after a delete succeeds"
  assert_eq "$(tail -1 "$STATE_DIR/gcloud/pool-ops")" "undelete" "gcp keyless: soft-deleted pool restored"
  assert_contains "$(cat "$STATE_DIR/gcloud/provider-ops")" "undelete $(gcp_provider_id)" "gcp keyless: soft-deleted provider restored"
  teardown
}

test_gcp_preflight_blocks_on_org_policy_billing_and_region() {
  setup
  run_gcp_keyless FAKE_GCLOUD_ORG_WIF=$'listPolicy:\n  allowedValues:\n  - https://token.actions.githubusercontent.com'
  assert_exit_nonzero "gcp preflight: an issuer allowlist without Launchpad fails"
  assert_contains "$LAST_LOG" "[FAIL] Your organization policy iam.workloadIdentityPoolProviders allows only listed issuers" "gcp preflight: names the org policy"
  assert_not_contains "$(calls gcloud)" "services enable" "gcp preflight: nothing changed"
  run_gcp_keyless FAKE_GCLOUD_BILLING=False
  assert_exit_nonzero "gcp preflight: billing off fails"
  assert_contains "$LAST_LOG" "[FAIL] Billing is not enabled" "gcp preflight: names billing"
  run_gcp_keyless FAKE_GCLOUD_ORG_LOCATIONS=$'listPolicy:\n  allowedValues:\n  - europe-west1'
  assert_exit_nonzero "gcp preflight: a disallowed region fails"
  assert_contains "$LAST_LOG" "does not allow us-central1" "gcp preflight: names the region"
  run_gcp_keyless FAKE_GCLOUD_ORG_LOCATIONS=$'listPolicy:\n  allowedValues:\n  - in:us-locations'
  assert_exit_zero "gcp preflight: a value group only warns"
  assert_contains "$LAST_LOG" "[WARN] Organization policy gcp.resourceLocations restricts locations through value groups" "gcp preflight: group warning"
  [ -f "$STATE_DIR/gcloud/pool" ] && pass "gcp preflight: a warning does not block" || fail "gcp preflight: warning blocked setup"
  teardown
}

test_gcp_preflight_only_skip_and_refresh() {
  setup
  run_gcp_keyless LAUNCHPAD_PREFLIGHT_ONLY=1
  assert_exit_zero "gcp preflight only: succeeds"
  assert_contains "$LAST_LOG" "Project preflight v1" "gcp preflight only: preflight ran"
  [ -f "$STATE_DIR/gcloud/pool" ] && fail "gcp preflight only: changed something" || pass "gcp preflight only: nothing changed"
  run_gcp_keyless FAKE_GCLOUD_BILLING=False LAUNCHPAD_SKIP_PREFLIGHT=1
  assert_exit_zero "gcp preflight skip: continues"
  run_script "$GCP_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_API_KEY=lp_key \
    LAUNCHPAD_COMPUTE_TYPE=gke_autopilot LAUNCHPAD_OIDC_ISSUER="$ISSUER" FAKE_GCLOUD_BILLING=False
  assert_exit_zero "gcp preflight: a refresh only warns"
  assert_contains "$LAST_LOG" "[WARN] Billing is not enabled" "gcp preflight: refresh downgrades FAIL to WARN"
  assert_eq "$(payload_field "['trust_mode']")" "web_identity" "gcp keyless refresh: asks for the switch"
  assert_eq "$(payload_field "['project_number']")" "123456789012" "gcp keyless refresh: reports the project number"
  teardown
}

test_gcp_bucket_name_taken_elsewhere_is_explained() {
  setup
  run_gcp_keyless FAKE_GCLOUD_BUCKET_TAKEN=1
  assert_exit_nonzero "gcp keyless: a taken bucket name fails"
  assert_contains "$LAST_LOG" "taken by another project" "gcp keyless: explains the bucket clash"
  teardown
}

test_gcp_keyless_needs_the_infrastructure_and_an_https_issuer() {
  setup
  run_script "$GCP_SH" LAUNCHPAD_OIDC_ISSUER="$ISSUER"
  assert_exit_nonzero "gcp keyless: no infrastructure id fails"
  assert_contains "$LAST_LOG" "LAUNCHPAD_INFRA_ID" "gcp keyless: names the missing id"
  run_gcp LAUNCHPAD_OIDC_ISSUER="http://launchpad.example"
  assert_exit_nonzero "gcp keyless: http issuer fails"
  assert_eq "$(calls gcloud)" "" "gcp keyless: nothing ran"
  teardown
}

test_gcp_keyless_mock_reports_the_derived_names() {
  setup
  SCRIPT_ARGS=--mock run_gcp_keyless LAUNCHPAD_GCP_PROJECT_ID=demo-proj
  assert_exit_zero "gcp keyless mock: succeeds"
  assert_eq "$(calls gcloud)" "" "gcp keyless mock: no gcloud"
  assert_eq "$(payload_field "['identity']['state_bucket']")" "$(gcp_bucket)" "gcp keyless mock: reports the bucket"
  teardown
}

test_gcp_undo_removes_one_infrastructure_then_everything() {
  setup
  run_gcp_keyless
  local other="0193a5b2-7c41-7d3e-9f00-998877665544"
  run_gcp_keyless LAUNCHPAD_INFRA_ID="$other"
  local callbacks; callbacks="$(wc -l < "$STATE_DIR/curl.log")"
  SCRIPT_ARGS=--undo run_script "$GCP_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID"
  assert_exit_zero "gcp undo: one infrastructure"
  assert_eq "$(cat "$STATE_DIR/gcloud/providers/$(gcp_provider_id)")" "DELETED" "gcp undo: its provider deleted"
  assert_not_contains "$(cat "$STATE_DIR/gcloud/sa-bindings")" "subject/infra:$INFRA_ID" "gcp undo: its impersonation binding removed"
  assert_contains "$(cat "$STATE_DIR/gcloud/sa-bindings")" "subject/infra:$other" "gcp undo: the other infrastructure keeps its binding"
  assert_contains "$LAST_LOG" "Other Launchpad infrastructures still use this project" "gcp undo: keeps shared objects"
  [ -f "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER" ] && pass "gcp undo: deployer kept while shared" || fail "gcp undo: deployer deleted while shared"
  SCRIPT_ARGS="--undo --all" run_script "$GCP_SH"
  assert_exit_zero "gcp undo --all: succeeds"
  assert_eq "$(cat "$STATE_DIR/gcloud/pool")" "DELETED" "gcp undo --all: pool deleted"
  [ -f "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER" ] && fail "gcp undo --all: deployer left" || pass "gcp undo --all: service accounts deleted"
  assert_contains "$LAST_LOG" "gcloud storage rm --recursive gs://$(gcp_bucket)" "gcp undo: state bucket kept, command printed"
  assert_contains "$LAST_LOG" "30 days" "gcp undo: says deletes are recoverable"
  assert_eq "$(wc -l < "$STATE_DIR/curl.log")" "$callbacks" "gcp undo: no callback"
  teardown
}

test_gcp_undo_needs_a_target() {
  setup
  SCRIPT_ARGS=--undo run_script "$GCP_SH"
  assert_exit_nonzero "gcp undo: no infrastructure and no --all fails"
  assert_eq "$(calls gcloud | grep -c delete)" "0" "gcp undo: deleted nothing"
  teardown
}


test_gcp_refuses_a_state_bucket_owned_by_another_project() {
  setup
  run_gcp_keyless
  : > "$STATE_DIR/curl.log"
  run_gcp_keyless FAKE_GCLOUD_BUCKET_OWNER=999999999999
  assert_exit_nonzero "gcp keyless: an existing bucket in another project fails"
  assert_contains "$LAST_LOG" "does not belong to project demo-proj" "gcp keyless: explains the foreign bucket"
  assert_eq "$(cat "$STATE_DIR/curl.log")" "" "gcp keyless: no callback with a foreign bucket"
  teardown
}

test_gcp_undo_keeps_shared_objects_when_listing_fails() {
  setup
  run_gcp_keyless
  SCRIPT_ARGS=--undo run_script "$GCP_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" FAKE_GCLOUD_PROVIDERS_LIST_FAILS=1
  assert_exit_zero "gcp undo: a failed listing still removes this infrastructure's access"
  assert_eq "$(cat "$STATE_DIR/gcloud/providers/$(gcp_provider_id)")" "DELETED" "gcp undo: its provider deleted"
  assert_eq "$(cat "$STATE_DIR/gcloud/pool")" "ACTIVE" "gcp undo: pool kept when the listing failed"
  [ -f "$STATE_DIR/gcloud/sa/$GCP_DEPLOYER" ] && pass "gcp undo: deployer kept when the listing failed" || fail "gcp undo: deployer deleted on a failed listing"
  assert_contains "$LAST_LOG" "Could not list the pool's other providers" "gcp undo: says why it kept them"
  teardown
}

test_azure_keyless_refresh_keeps_the_secret_unless_launchpad_switched() {
  setup
  run_azure
  run_script "$AZURE_SH" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_API_KEY=lp_key LAUNCHPAD_RESOURCE_GROUP=launchpad-demo LAUNCHPAD_COMPUTE_TYPE=aks \
    LAUNCHPAD_AZURE_TRUST_MODE=web_identity LAUNCHPAD_OIDC_ISSUER="$ISSUER" \
    FAKE_CURL_CODE=201 FAKE_CURL_BODY='{"status":"recorded","trust_mode":"client_secret"}'
  assert_exit_zero "azure keyless refresh: a recorded refresh succeeds"
  [ -f "$STATE_DIR/az/creds/deleted" ] && fail "azure keyless refresh: deleted the secret Launchpad still uses" \
    || pass "azure keyless refresh: the secret stays while Launchpad still uses it"
  teardown
}


test_azure_replaces_an_assignment_without_the_condition() {
  setup
  run_azure
  printf '' > "$STATE_DIR/az/assignment-condition"
  run_azure
  assert_exit_zero "azure: rerun with an old unconditioned assignment succeeds"
  assert_eq "$(cat "$STATE_DIR/az/assignment-ops")" "deleted" "azure: the unconditioned assignment is replaced"
  assert_contains "$(cat "$STATE_DIR/az/assignment-condition")" "roleAssignments/write" "azure: the new assignment carries the condition"
  run_azure
  assert_eq "$(cat "$STATE_DIR/az/assignment-ops")" "deleted" "azure: a conditioned assignment is left alone"
  teardown
}


test_gcp_fresh_run_grants_exactly_the_policy
test_gcp_rerun_is_idempotent
test_gcp_rerun_removes_stale_roles
test_gcp_cloud_run_roles
test_gcp_preflight_failures_change_nothing
test_gcp_permission_denied_is_readable
test_gcp_mock_and_dry_run
test_gcp_callback_failure_is_explained
test_azure_fresh_run
test_azure_rerun_converges_and_rotates_the_secret
test_gcp_gce_uses_a_conditioned_custom_role
test_gcp_cloud_run_creates_no_custom_role
test_gcp_second_compute_type_keeps_the_first_ones_roles
test_gcp_union_detects_types_from_roles_without_a_record
test_azure_second_compute_type_keeps_the_first_ones_actions
test_azure_waits_for_propagation
test_azure_preflight_failures_change_nothing
test_azure_permission_denied_is_readable
test_azure_mock_dry_run_and_refresh
test_azure_container_apps_role
test_dashboard_shaped_commands
test_truncated_download_runs_nothing
test_azure_refuses_an_app_it_does_not_own
test_refresh_api_key_never_on_the_curl_command_line
test_callback_url_http_only_for_exact_localhost
test_azure_consent_mode_creates_no_app_and_no_secret
test_azure_consent_mode_adopts_the_consented_principal
test_azure_consent_mode_needs_the_platform_app_id
test_azure_consent_dry_run_and_mock
test_azure_consent_refresh_switches_an_existing_connection
test_azure_keyless_mode_creates_a_federated_credential_and_no_secret
test_azure_keyless_rerun_converges_and_corrects_drift
test_azure_keyless_refresh_switches_and_deletes_the_old_secret
test_azure_keyless_keeps_the_secret_when_launchpad_refuses
test_azure_keyless_needs_the_issuer_and_the_infrastructure
test_azure_keyless_dry_run_and_mock
test_gcp_keyless_sets_up_pool_provider_binding_and_bucket
test_gcp_keyless_matches_the_server_side_names
test_gcp_builder_account_and_source_bucket
test_gcp_keyless_rerun_converges_and_restores_soft_deleted
test_gcp_preflight_blocks_on_org_policy_billing_and_region
test_gcp_preflight_only_skip_and_refresh
test_gcp_bucket_name_taken_elsewhere_is_explained
test_gcp_keyless_needs_the_infrastructure_and_an_https_issuer
test_gcp_keyless_mock_reports_the_derived_names
test_gcp_undo_removes_one_infrastructure_then_everything
test_gcp_undo_needs_a_target
test_gcp_refuses_a_state_bucket_owned_by_another_project
test_gcp_undo_keeps_shared_objects_when_listing_fails
test_azure_keyless_refresh_keeps_the_secret_unless_launchpad_switched
test_azure_replaces_an_assignment_without_the_condition

if [ "$FAILURES" -ne 0 ]; then
  echo ""
  echo "$FAILURES assertion(s) failed."
  exit 1
fi
echo ""
echo "All assertions passed."
