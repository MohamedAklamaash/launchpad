#!/bin/bash
# Exercises delete_azure_launchpad.sh against a stubbed `az` (fake_az.sh): the dry run changes
# nothing, access goes before resources, a script-created group is deleted whole and a customer's
# group only loses tagged resources, hidden node groups and Key Vaults are cleaned, retries and
# refusals behave, and --verify reports leftovers with costs and exit codes 0 / 2 / 3.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
TEARDOWN_SH="$REPO_ROOT/app_scripts/delete_azure_launchpad.sh"
BASH_BIN="$(command -v bash)"
INFRA_ID="0193a5b2-7c41-7d3e-9f00-112233445566"
SUB="11111111-2222-3333-4444-555555555555"
RG="launchpad-112233445566"
HIDDEN="MC_${RG}_aks-1_eastus"
PLATFORM_APP="cccccccc-dddd-eeee-ffff-000000000000"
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
assert_exit() { [ "$LAST_EXIT" = "$1" ] && pass "$2" || { fail "$2 (exit $LAST_EXIT, wanted $1)"; echo "$LAST_LOG"; }; }

setup() {
  STATE_DIR="$(mktemp -d)"
  TMP_BIN="$STATE_DIR/bin"
  A="$STATE_DIR/az"
  mkdir -p "$TMP_BIN" "$A" "$STATE_DIR/tmp"
  cp "$SCRIPT_DIR/fake_az.sh" "$TMP_BIN/az"
  chmod +x "$TMP_BIN/az"
}
teardown() { rm -rf "$STATE_DIR"; }

run_teardown() {
  set +e
  env PATH="$TMP_BIN:$PATH" TMPDIR="$STATE_DIR/tmp" FAKE_AZ_STATE="$A" LAUNCHPAD_RETRY_SLEEP=0 \
    LAUNCHPAD_INFRA_ID="$INFRA_ID" "$@" "$BASH_BIN" "${TEARDOWN_SCRIPT:-$TEARDOWN_SH}" ${SCRIPT_ARGS:-} \
    >"$STATE_DIR/stdout.log" 2>"$STATE_DIR/stderr.log"
  LAST_EXIT=$?
  set -e
  LAST_OUT="$(cat "$STATE_DIR/stdout.log")"
  LAST_LOG="$(cat "$STATE_DIR/stdout.log" "$STATE_DIR/stderr.log")"
}
yes_run() { run_teardown LAUNCHPAD_ASSUME_YES=1 "$@"; }
ops() { cat "$A/ops.log" 2>/dev/null || true; }
calls() { cat "$A/calls.log" 2>/dev/null || true; }
mutating_calls() { calls | grep -E '^(group delete|resource delete|role assignment delete|role definition delete|ad app delete|ad sp delete|keyvault purge|storage blob delete|storage account delete|tag update)' || true; }
ops_line() { grep -n -m1 -F "$1" < <(ops) | cut -d: -f1; }

add_resource() {
  local rg="$1" type="$2" name="$3" tag="-"
  [ "${4:-tagged}" = tagged ] && tag="launchpad-infra=$INFRA_ID"
  printf '%s\t%s\t%s\teastus\t%s\t%s\n' "/subscriptions/$SUB/resourceGroups/$rg/providers/$type/$name" "$type" "$name" "$rg" "$tag" >> "$A/resources.tsv"
}
state_account() { printf '%s/%s' "$SUB" "$RG" | sha256sum | cut -c1-20 | sed 's/^/lptf/'; }

seed_footprint() {
  printf '%s' "$RG" > "$A/group"
  touch "$A/app" "$A/sp" "$A/assignment"
  echo '{"Actions":[]}' > "$A/role.json"
  : > "$A/resources.tsv"
  add_resource "$RG" Microsoft.ContainerService/managedClusters aks-1
  add_resource "$RG" Microsoft.Network/publicIPAddresses pip-1
  add_resource "$RG" Microsoft.Network/virtualNetworks vnet-1
  add_resource "$RG" Microsoft.Network/privateEndpoints pe-1
  add_resource "$RG" Microsoft.KeyVault/vaults kv1
  add_resource "$HIDDEN" Microsoft.Compute/virtualMachineScaleSets vmss-1
  echo "$HIDDEN" > "$A/hidden-groups"
  printf '%s\t/subscriptions/%s/resourcegroups/%s/providers/Microsoft.ContainerService/managedClusters/aks-1\n' \
    "$HIDDEN" "$SUB" "$RG" > "$A/managed-by"
  echo "$HIDDEN" > "$A/aks-node-groups"
  echo kv1 > "$A/vaults"
  echo "$(state_account)" > "$A/storage-accounts"
  echo "$(state_account)/infra/$INFRA_ID.tfstate" > "$A/blobs"
}
seed_script_group() { seed_footprint; printf 'app=launchpad\n' > "$A/rg-tags"; }
seed_customer_group() {
  seed_footprint
  : > "$A/rg-tags"
  add_resource "$RG" Microsoft.Storage/storageAccounts customer-data untagged
  printf 'other-sa\n' >> "$A/storage-accounts"
}

test_help_and_flags() {
  setup
  SCRIPT_ARGS=--help run_teardown
  assert_exit 0 "help exits 0"
  assert_contains "$LAST_OUT" "Launchpad writes no Azure DNS records" "help says there is no DNS or diagnostic setting to remove"
  SCRIPT_ARGS=--json run_teardown
  assert_exit 1 "--json without --verify is refused"
  assert_contains "$LAST_LOG" "--json only works together with --verify" "--json refusal explains itself"
  teardown
}

test_dry_run_changes_nothing() {
  setup; seed_script_group
  SCRIPT_ARGS=--dry-run run_teardown
  assert_exit 0 "dry run exits 0"
  assert_contains "$LAST_OUT" "resource group $RG, created by Launchpad's setup script" "dry run lists the group"
  assert_contains "$LAST_OUT" "custom role definition \"Launchpad Deployer $RG 11111111\"" "dry run lists the role"
  assert_contains "$LAST_OUT" "app registration launchpad-$RG" "dry run lists the app registration"
  assert_contains "$LAST_OUT" "hidden resource group $HIDDEN" "dry run lists the hidden node group"
  assert_contains "$LAST_OUT" "purge Key Vault kv1" "dry run lists the vault"
  assert_contains "$LAST_OUT" "Dry run finished. Nothing was changed." "dry run says it changed nothing"
  assert_eq "$(mutating_calls)" "" "dry run makes no mutating az call"
  assert_eq "$(ops)" "" "dry run deletes nothing"
  teardown
}

test_full_run_on_script_created_group() {
  setup; seed_script_group
  yes_run
  assert_exit 0 "full run exits 0"
  assert_contains "$LAST_OUT" "Nothing left" "full run ends with Nothing left"
  assert_contains "$LAST_OUT" "RESULT: nothing billable left" "full run ends clean"
  local assignment role app group hidden vault
  assignment="$(ops_line assignment-deleted)"; role="$(ops_line role-deleted)"; app="$(ops_line app-deleted)"
  group="$(ops_line "group-deleted $RG")"; hidden="$(ops_line "group-deleted $HIDDEN")"; vault="$(ops_line "vault-purged kv1")"
  if [ "$assignment" -lt "$role" ] && [ "$role" -lt "$app" ] && [ "$app" -lt "$group" ] && [ "$group" -lt "$hidden" ] && [ "$hidden" -lt "$vault" ]; then
    pass "order: assignment, role, app registration, group, hidden group, vault purge"
  else
    fail "order wrong: $(ops | tr '\n' ' ')"
  fi
  [ ! -f "$A/group" ] && [ ! -s "$A/hidden-groups" ] && [ ! -s "$A/deleted-vaults.tsv" ] && pass "group, hidden group and vault are gone" || fail "something survived"
  assert_not_contains "$(ops)" "sp-deleted" "no explicit service principal delete (the app delete removes it)"

  local before after
  before="$(ops | wc -l)"
  yes_run
  after="$(ops | wc -l)"
  assert_exit 0 "second run exits 0"
  assert_contains "$LAST_OUT" "Nothing to remove." "second run is a no-op"
  assert_eq "$after" "$before" "second run deletes nothing"
  teardown
}

test_customer_owned_group_only_loses_tagged_resources() {
  setup; seed_customer_group
  yes_run
  assert_exit 0 "customer-owned run exits 0"
  assert_not_contains "$(ops)" "group-deleted $RG" "the customer's group is never deleted"
  assert_contains "$(cat "$A/resources.tsv")" "customer-data" "the untagged resource is untouched"
  assert_not_contains "$(cat "$A/resources.tsv")" "pip-1" "tagged resources are deleted"
  assert_contains "$LAST_OUT" "pass 2/5" "a blocked delete is retried in a later pass"
  assert_not_contains "$(cat "$A/resources.tsv")" "vnet-1" "the vnet goes once the private endpoint is gone"
  assert_contains "$(ops)" "blob-deleted $(state_account)/infra/$INFRA_ID.tfstate" "the state blob is deleted"
  assert_contains "$(ops)" "storage-account-deleted $(state_account)" "the emptied state account is deleted"
  assert_not_contains "$(cat "$A/storage-accounts")" "$(state_account)" "state account is gone"
  assert_contains "$(cat "$A/storage-accounts")" "other-sa" "another storage account is untouched"
  assert_contains "$(ops)" "group-deleted $HIDDEN" "the hidden node group is deleted"
  assert_contains "$(ops)" "vault-purged kv1" "the soft-deleted vault is purged"
  assert_contains "$LAST_OUT" "RESULT: nothing billable left" "customer-owned run ends clean"
  teardown
}

test_a_lookalike_hidden_group_of_another_cluster_is_kept() {
  setup; seed_script_group
  local stranger="MC_${RG}_theirs_eastus"
  echo "$stranger" >> "$A/hidden-groups"
  printf '%s\t/subscriptions/%s/resourcegroups/someone-else/providers/Microsoft.ContainerService/managedClusters/theirs\n' \
    "$stranger" "$SUB" >> "$A/managed-by"
  yes_run
  assert_not_contains "$(ops)" "group-deleted $stranger" "a matching name managed from another group is kept"
  assert_contains "$(ops)" "group-deleted $HIDDEN" "this cluster's node group is still deleted"
  teardown
}

test_group_shared_with_another_infrastructure_is_kept() {
  setup; seed_script_group
  printf '%s\t%s\t%s\teastus\t%s\t%s\n' "/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.App/containerApps/sibling" \
    Microsoft.App/containerApps sibling "$RG" "launchpad-infra=0193a5b2-7c41-7d3e-9f00-998877665544" >> "$A/resources.tsv"
  yes_run
  assert_exit 0 "shared-group run exits 0"
  assert_contains "$LAST_OUT" "Other Launchpad infrastructures use $RG" "says the group is shared"
  assert_not_contains "$(ops)" "group-deleted $RG" "a group another infrastructure uses is never deleted"
  assert_contains "$(cat "$A/resources.tsv")" "sibling" "the other infrastructure's resource is untouched"
  assert_not_contains "$(cat "$A/resources.tsv")" "pip-1" "this infrastructure's tagged resources are deleted"
  assert_not_contains "$(ops)" "role-deleted" "the shared custom role stays"
  assert_not_contains "$(ops)" "app-deleted" "the shared app registration stays"
  teardown
}

test_keep_resource_group() {
  setup; seed_script_group
  SCRIPT_ARGS=--keep-resource-group yes_run
  assert_exit 0 "--keep-resource-group exits 0"
  assert_not_contains "$(ops)" "group-deleted $RG" "--keep-resource-group never deletes the group"
  assert_contains "$(ops)" "resource-deleted" "--keep-resource-group still deletes tagged resources"
  [ -f "$A/group" ] && pass "the group still exists" || fail "the group was deleted"
  teardown
}

test_purge_protected_vault_is_retained() {
  setup; seed_script_group
  yes_run FAKE_AZ_PURGE_PROTECTED=1
  assert_exit 0 "purge-protected vault does not fail the run"
  assert_contains "$LAST_OUT" "RETAINED (costs nothing): Key Vault kv1" "vault reported as retained"
  assert_contains "$LAST_OUT" "az keyvault purge --name kv1 --location eastus" "purge command printed"
  assert_contains "$LAST_OUT" "2027-03-16T00:00:00Z" "scheduled purge date printed"
  assert_contains "$LAST_OUT" "RESULT: nothing billable left" "retained vault is not billable"
  assert_not_contains "$LAST_OUT" "Nothing left" "no Nothing left claim while a vault remains"
  teardown
}

test_group_delete_retries() {
  setup; seed_script_group
  yes_run FAKE_AZ_GROUP_DELETE_FAILS=2
  assert_exit 0 "group delete failing twice still succeeds"
  assert_contains "$LAST_OUT" "attempt 2/5 failed" "retry reported"
  assert_contains "$(ops)" "group-deleted $RG" "group deleted on the third attempt"
  teardown

  setup; seed_script_group
  yes_run FAKE_AZ_GROUP_DELETE_FAILS=9
  assert_exit 1 "five failed attempts stop the run"
  assert_contains "$LAST_LOG" "Re-running after fixing the cause is safe" "failure says re-running is safe"
  [ -f "$A/group" ] && pass "group still exists after giving up" || fail "group vanished"
  teardown
}

test_authorization_failure_is_explained() {
  setup; seed_script_group
  yes_run FAKE_AZ_DENY="group delete"
  assert_exit 1 "AuthorizationFailed stops the run"
  assert_contains "$LAST_LOG" "Microsoft.Resources/subscriptions/resourceGroups/{read,delete}" "message names the permission"
  assert_contains "$(ops)" "app-deleted" "access was already removed first"
  teardown
}

test_consent_mode_keeps_the_platform_service_principal() {
  setup; seed_customer_group
  printf 'launchpad-infra-%s=consent\n' "$INFRA_ID" > "$A/rg-tags"
  rm -f "$A/app"
  yes_run LAUNCHPAD_AZURE_TRUST_MODE=consent LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID="$PLATFORM_APP"
  assert_exit 0 "consent run exits 0"
  assert_contains "$(ops)" "assignment-deleted" "role assignment removed"
  assert_not_contains "$(ops)" "sp-deleted" "Launchpad's service principal is kept"
  assert_not_contains "$(ops)" "app-deleted" "no app registration to delete in consent mode"
  [ -f "$A/sp" ] && pass "service principal still present" || fail "service principal removed"
  assert_not_contains "$(cat "$A/rg-tags")" "launchpad-infra-$INFRA_ID" "consent tag removed from the surviving group"
  teardown

  setup; seed_customer_group
  rm -f "$A/app"
  yes_run LAUNCHPAD_AZURE_TRUST_MODE=consent LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID="$PLATFORM_APP" LAUNCHPAD_REMOVE_CONSENT=1
  assert_contains "$(ops)" "sp-deleted $PLATFORM_APP" "LAUNCHPAD_REMOVE_CONSENT=1 removes the service principal"
  teardown
}

test_unowned_app_registration_is_skipped() {
  setup; seed_script_group
  yes_run FAKE_AZ_FOREIGN_APP=1
  assert_exit 0 "unowned app registration does not stop the rest"
  assert_contains "$LAST_LOG" "is not owned by you" "refusal explained"
  assert_not_contains "$(ops)" "app-deleted" "unowned app registration kept"
  assert_contains "$(ops)" "group-deleted $RG" "the rest still ran"
  assert_contains "$LAST_OUT" "app registration still exists" "verify lists the app registration"
  teardown

  setup; seed_script_group
  yes_run FAKE_AZ_FOREIGN_APP=1 LAUNCHPAD_DELETE_UNOWNED=1
  assert_contains "$(ops)" "app-deleted" "LAUNCHPAD_DELETE_UNOWNED=1 deletes it"
  teardown
}

test_verify_reports_leftovers() {
  setup; seed_script_group
  SCRIPT_ARGS=--verify run_teardown
  assert_exit 2 "verify with billable leftovers exits 2"
  assert_contains "$LAST_OUT" "RESULT: billable resources remain (~\$5.06/day)" "total cost estimate"
  assert_contains "$LAST_OUT" "az resource delete --ids \"/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Network/publicIPAddresses/pip-1\"" "per-leftover command"
  assert_contains "$LAST_OUT" "az group delete --name \"$HIDDEN\" --yes" "hidden group command"
  assert_contains "$LAST_OUT" "az ad app delete --id" "app registration command"
  assert_eq "$(mutating_calls)" "" "verify makes no mutating call"
  assert_eq "$(ops)" "" "verify deletes nothing"
  teardown
}

test_verify_clean_and_unchecked() {
  setup
  SCRIPT_ARGS=--verify run_teardown
  assert_exit 0 "verify on a clean subscription exits 0"
  assert_contains "$LAST_OUT" "RESULT: nothing billable left" "clean result line"
  teardown

  setup
  SCRIPT_ARGS=--verify run_teardown FAKE_AZ_LIST_FAILS="keyvault list-deleted"
  assert_exit 3 "a failing list exits 3"
  assert_contains "$LAST_OUT" "RESULT: could not check everything" "unchecked result line"
  assert_not_contains "$LAST_OUT" "nothing billable left" "never clean while a check failed"
  teardown

  setup; seed_script_group
  SCRIPT_ARGS=--verify run_teardown FAKE_AZ_LIST_FAILS="keyvault list-deleted"
  assert_exit 2 "billable leftovers win over an unchecked scope"
  teardown
}

json_check() {
  python3 - "$STATE_DIR/stdout.log" "$1" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
expect = sys.argv[2]
assert set(doc) == {"ok", "leftovers", "usd_per_day_total", "checked_scopes", "unchecked_scopes", "checked_at", "checker"}, sorted(doc)
assert isinstance(doc["ok"], bool) and doc["checker"] == "customer_script"
assert isinstance(doc["usd_per_day_total"], (int, float))
assert doc["checked_at"].endswith("Z")
for item in doc["leftovers"]:
    assert set(item) == {"kind", "id", "name", "location", "billable", "usd_per_day", "owner", "status", "reason", "manual_commands"}, item
    assert item["kind"].startswith("azure:") and isinstance(item["billable"], bool)
    assert item["usd_per_day"] is None or isinstance(item["usd_per_day"], (int, float))
    assert item["owner"] in ("sweep", "access") and item["status"] in ("present", "retained", "manual")
    assert item["manual_commands"] and all(c.startswith("az ") for c in item["manual_commands"])
billable = [i for i in doc["leftovers"] if i["billable"] and i["status"] == "present"]
assert doc["ok"] == (not billable and not doc["unchecked_scopes"]), doc["ok"]
if expect == "leftovers":
    assert not doc["ok"] and abs(doc["usd_per_day_total"] - 5.06) < 0.001, doc["usd_per_day_total"]
    assert any(i["kind"] == "azure:Microsoft.Network/publicIPAddresses" and i["usd_per_day"] == 0.12 for i in doc["leftovers"])
elif expect == "unchecked":
    assert doc["unchecked_scopes"] and not doc["ok"]
elif expect == "clean":
    assert doc["ok"] and not doc["leftovers"] and doc["checked_scopes"]
PY
}

test_verify_json() {
  setup; seed_script_group
  SCRIPT_ARGS="--verify --json" run_teardown
  assert_exit 2 "json verify with leftovers exits 2"
  json_check leftovers && pass "json matches the schema and the leftovers" || fail "json check failed: $(cat "$STATE_DIR/stdout.log")"
  teardown

  setup
  SCRIPT_ARGS="--verify --json" run_teardown FAKE_AZ_LIST_FAILS="keyvault list-deleted"
  assert_exit 3 "json verify with a failing list exits 3"
  json_check unchecked && pass "json lists the unchecked scope" || fail "json check failed: $(cat "$STATE_DIR/stdout.log")"
  teardown

  setup
  SCRIPT_ARGS="--verify --json" run_teardown
  assert_exit 0 "json verify on a clean subscription exits 0"
  json_check clean && pass "clean json is ok with no leftovers" || fail "json check failed: $(cat "$STATE_DIR/stdout.log")"
  teardown
}

test_subscription_mismatch_changes_nothing() {
  setup; seed_script_group
  yes_run LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID="99999999-2222-3333-4444-555555555555"
  assert_exit 1 "subscription mismatch aborts"
  assert_contains "$LAST_LOG" "Nothing was changed" "message says nothing changed"
  assert_eq "$(mutating_calls)" "" "no mutating call before the abort"
  teardown
}

test_truncated_download_runs_nothing() {
  setup; seed_script_group
  sed '$d' "$TEARDOWN_SH" > "$STATE_DIR/truncated.sh"
  TEARDOWN_SCRIPT="$STATE_DIR/truncated.sh" yes_run
  assert_exit 0 "truncated script exits quietly"
  assert_eq "$(calls)" "" "truncated script made no az call"
  teardown
}

test_help_and_flags
test_dry_run_changes_nothing
test_full_run_on_script_created_group
test_customer_owned_group_only_loses_tagged_resources
test_a_lookalike_hidden_group_of_another_cluster_is_kept
test_group_shared_with_another_infrastructure_is_kept
test_keep_resource_group
test_purge_protected_vault_is_retained
test_group_delete_retries
test_authorization_failure_is_explained
test_consent_mode_keeps_the_platform_service_principal
test_unowned_app_registration_is_skipped
test_verify_reports_leftovers
test_verify_clean_and_unchecked
test_verify_json
test_subscription_mismatch_changes_nothing
test_truncated_download_runs_nothing

if [ "$FAILURES" -gt 0 ]; then
  echo "$FAILURES check(s) failed"
  exit 1
fi
echo "all checks passed"
