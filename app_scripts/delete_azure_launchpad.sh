#!/bin/bash
set -uo pipefail

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: delete_azure_launchpad.sh [--dry-run] [--verify [--json]] [--keep-resource-group]

Removes Launchpad completely from ONE Azure infrastructure, down to the last billable bit.
Run it in Azure Cloud Shell (or anywhere `az` is signed in) as someone who can delete the resource
group and its role assignments (Owner on the subscription or the group), and who owns Launchpad's
app registration or is an Application Administrator.

Order of work (every step is idempotent: re-running skips what is already gone):
  1. Lists everything it found and asks you to type the resource group name.
  2. Records the Key Vaults and the hidden AKS / Container Apps resource groups before deleting.
  3. Removes Launchpad's access first: its role assignments, the custom role "Launchpad Deployer ...",
     the app registration "launchpad-<resource group>" (with its secrets and federated credential).
     Consent mode only removes the role assignment and the group's launchpad-infra-<id> tag; Launchpad's
     own service principal stays unless LAUNCHPAD_REMOVE_CONSENT=1 (that revokes consent tenant-wide).
  4. Deletes the resources. A resource group the setup script created (tag app=launchpad) is deleted
     whole, with everything in it, and waits for Azure to finish. A group that was already yours, or any
     group with --keep-resource-group, only loses resources tagged launchpad-infra=<infrastructure id>
     plus the Terraform state blob; nothing untagged is touched.
  5. Deletes the hidden node / infrastructure groups (MC_<group>_*, ME_*) the cluster left behind.
  6. Purges the soft-deleted Key Vaults. A vault with purge protection cannot be purged: it is reported
     as retained (it costs nothing) with the command to run after its scheduled purge date.
  7. Runs --verify and exits with its exit code.

--verify only reads. It prints what is still there, a rough cost per day, and the az command that
removes each leftover. Exit 0: nothing billable left. Exit 2: something billable is left. Exit 3:
something could not be checked, so "clean" cannot be claimed. --json (with --verify) prints only one
JSON object.

Launchpad writes no Azure DNS records and creates no subscription-level diagnostic settings, so the
script has nothing to remove there.

Options:
  --dry-run               Print exactly what would be deleted. Change nothing.
  --verify                Read-only leftover report.
  --json                  With --verify, print a single JSON object and nothing else.
  --keep-resource-group   Never delete the resource group itself.

Environment variables (the dashboard's command sets these for you):
  LAUNCHPAD_INFRA_ID                  Infrastructure id (UUID). Required.
  LAUNCHPAD_AZURE_SUBSCRIPTION_ID     Subscription to select with `az account set`.
  LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID  Abort, changing nothing, if the active subscription differs.
  LAUNCHPAD_RESOURCE_GROUP            Resource group (default: launchpad-<last part of the infrastructure id>).
  LAUNCHPAD_AZURE_TRUST_MODE          "client_secret" (default), "web_identity" or "consent".
  LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID  Launchpad's app id (consent mode).
  LAUNCHPAD_ASSUME_YES                "1" skips the typed confirmation.
  LAUNCHPAD_DELETE_UNOWNED            "1" also deletes an app registration you do not own.
  LAUNCHPAD_REMOVE_CONSENT            "1" also deletes Launchpad's service principal (consent mode).
  LAUNCHPAD_RETRY_SLEEP               Seconds between retries (default 10).
USAGE
  exit 0
fi

# Everything lives in main, called on the last line, so a truncated download runs nothing.
main() {

{ set +x; } 2>/dev/null
DRY_RUN=0
VERIFY=0
JSON=0
KEEP_RG=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --verify) VERIFY=1 ;;
    --json) JSON=1 ;;
    --keep-resource-group) KEEP_RG=1 ;;
    *) _fail "Unknown option: $arg (try --help)" ;;
  esac
done
[ "$JSON" = "0" ] || [ "$VERIFY" = "1" ] || _fail "--json only works together with --verify."

INFRA_ID="${LAUNCHPAD_INFRA_ID:-}"
[[ "$INFRA_ID" =~ ^[0-9a-fA-F-]{36}$ ]] \
  || _fail "LAUNCHPAD_INFRA_ID (the infrastructure id, a UUID) is missing. Copy the full command from the dashboard again."
RESOURCE_GROUP="${LAUNCHPAD_RESOURCE_GROUP:-launchpad-${INFRA_ID##*-}}"
[[ "$RESOURCE_GROUP" =~ ^[-A-Za-z0-9_.()]{1,90}$ ]] && [[ "$RESOURCE_GROUP" != *. ]] \
  || _fail "LAUNCHPAD_RESOURCE_GROUP '$RESOURCE_GROUP' is not a valid resource group name."
TRUST_MODE="${LAUNCHPAD_AZURE_TRUST_MODE:-client_secret}"
PLATFORM_CLIENT_ID="${LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID:-}"
case "$TRUST_MODE" in
  client_secret|web_identity) ;;
  consent)
    [[ "$PLATFORM_CLIENT_ID" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] \
      || _fail "Consent mode needs LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID (Launchpad's app id). Copy the full command from the dashboard again." ;;
  *) _fail "LAUNCHPAD_AZURE_TRUST_MODE must be client_secret, web_identity or consent (got '$TRUST_MODE')." ;;
esac
RETRY_SLEEP="${LAUNCHPAD_RETRY_SLEEP:-10}"
[[ "$RETRY_SLEEP" =~ ^[0-9]+$ ]] || _fail "LAUNCHPAD_RETRY_SLEEP must be a whole number of seconds."

command -v az >/dev/null 2>&1 \
  || _fail "The Azure CLI (az) is not installed. Open Azure Cloud Shell (https://shell.azure.com) and run the command there."
az account show >/dev/null 2>&1 || _fail "az is not signed in. Run: az login"
WANTED_SUBSCRIPTION="${LAUNCHPAD_AZURE_SUBSCRIPTION_ID:-}"
if [ -n "$WANTED_SUBSCRIPTION" ]; then
  az account set --subscription "$WANTED_SUBSCRIPTION" >/dev/null 2>&1 \
    || _fail "Cannot select subscription '$WANTED_SUBSCRIPTION'. Run: az account list -o table"
fi
SUBSCRIPTION_ID="$(az account show --query id -o tsv)"
EXPECTED_SUBSCRIPTION="${LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID:-$WANTED_SUBSCRIPTION}"
if [ -n "$EXPECTED_SUBSCRIPTION" ] && [ "$SUBSCRIPTION_ID" != "$EXPECTED_SUBSCRIPTION" ]; then
  _fail "This infrastructure was created for subscription '$EXPECTED_SUBSCRIPTION', but the active subscription is '$SUBSCRIPTION_ID'. Nothing was changed. Run: az account set --subscription $EXPECTED_SUBSCRIPTION"
fi

SCOPE="/subscriptions/${SUBSCRIPTION_ID}/resourceGroups/${RESOURCE_GROUP}"
ROLE_NAME="Launchpad Deployer ${RESOURCE_GROUP} ${SUBSCRIPTION_ID:0:8}"
APP_NAME="launchpad-${RESOURCE_GROUP}"
STATE_ACCOUNT="lptf$(printf '%s/%s' "${SUBSCRIPTION_ID,,}" "$RESOURCE_GROUP" | sha256sum | cut -c1-20)"
STATE_BLOB_NAME="infra/${INFRA_ID}.tfstate"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
_reset_report

if [ "$VERIFY" = "1" ]; then
  MODE=verify
  _say "Launchpad Azure leftover check"
  _say "  Subscription:   $SUBSCRIPTION_ID"
  _say "  Resource group: $RESOURCE_GROUP"
  _say "  Infrastructure: $INFRA_ID"
  _say "  Read-only: nothing is created, changed or deleted."
  _say ""
  _report_and_exit
fi

MODE=run
echo "Launchpad: remove Azure infrastructure"
echo "  Subscription:   $SUBSCRIPTION_ID"
echo "  Resource group: $RESOURCE_GROUP"
echo "  Infrastructure: $INFRA_ID"
echo "  Trust mode:     $TRUST_MODE"
[ "$DRY_RUN" = "1" ] && echo "  Mode:           DRY RUN (nothing is changed)"
echo ""

_inventory
_print_plan

if [ "$PLAN_ITEMS" = "0" ]; then
  echo "Nothing to remove."
  [ "$DRY_RUN" = "1" ] && exit 0
  MODE=verify
  _reset_report
  _report_and_exit
fi

if [ "$DRY_RUN" = "1" ]; then
  echo ""
  echo "Dry run finished. Nothing was changed."
  exit 0
fi

_confirm

_remove_access
_remove_resources
_remove_hidden_groups
_purge_vaults

echo ""
echo "==> Checking what is left"
MODE=verify
_reset_report
_report_and_exit
}

########################################
# HELPERS
########################################

_fail() {
  echo "" >&2
  echo "ERROR: $*" >&2
  exit 1
}

_say() {
  [ "$JSON" = "1" ] || printf '%s\n' "$*"
}

_confirm() {
  [ "${LAUNCHPAD_ASSUME_YES:-0}" = "1" ] && return 0
  local answer
  printf 'Type the resource group name (%s) to confirm: ' "$RESOURCE_GROUP"
  if ! { read -r answer </dev/tty; } 2>/dev/null; then
    echo "" >&2
    echo "ERROR: no terminal to confirm on. Re-run with LAUNCHPAD_ASSUME_YES=1 to skip the prompt." >&2
    exit 1
  fi
  [ "$answer" = "$RESOURCE_GROUP" ] || _fail "The name did not match. Nothing was changed."
}

_needed_for() {
  case "$1" in
    *"group delete"*|*"group list"*|*"group exists"*|*"group show"*)
      echo "Microsoft.Resources/subscriptions/resourceGroups/{read,delete} and delete on every resource inside (Owner on the group covers it)" ;;
    *"resource delete"*|*"resource list"*|*"resource show"*)
      echo "Microsoft.Resources/subscriptions/resources/read and <provider>/<type>/delete on each resource" ;;
    *"role assignment"*)
      echo "Microsoft.Authorization/roleAssignments/read and Microsoft.Authorization/roleAssignments/delete (Owner or User Access Administrator)" ;;
    *"role definition"*)
      echo "Microsoft.Authorization/roleDefinitions/read and Microsoft.Authorization/roleDefinitions/delete (Owner or User Access Administrator)" ;;
    *"ad app"*|*"ad sp"*|*"signed-in-user"*)
      echo "ownership of the app registration, or the Application Administrator / Cloud Application Administrator directory role" ;;
    *keyvault*)
      echo "Microsoft.KeyVault/deletedVaults/read, Microsoft.KeyVault/locations/deletedVaults/read and Microsoft.KeyVault/locations/deletedVaults/purge/action (Key Vault Contributor, or Owner)" ;;
    *storage*)
      echo "Storage Blob Data Contributor on the state storage account, and Microsoft.Storage/storageAccounts/{read,delete}" ;;
    *tag*)
      echo "Microsoft.Resources/tags/write on the resource group" ;;
    *)
      echo "Owner on the subscription or resource group" ;;
  esac
}

_abort_azure() {
  local label="$1" out="$2"
  echo "" >&2
  echo "ERROR: Azure rejected the step '$label':" >&2
  printf '%s\n' "$out" | sed 's/^/  /' >&2
  case "$out" in
    *AuthorizationFailed*|*"does not have authorization"*|*"Insufficient privileges"*|*AuthorizationPermissionMismatch*|*Forbidden*)
      echo "" >&2
      echo "Your Azure identity is missing a permission for this step, or a policy or deny assignment blocks it." >&2
      echo "Needed: $(_needed_for "$label")" >&2 ;;
    *ScopeLocked*|*"cannot be deleted because"*|*"has a delete lock"*)
      echo "" >&2
      echo "A resource lock blocks the delete. List it with: az lock list --resource-group $RESOURCE_GROUP -o table" >&2
      echo "Remove it with: az lock delete --ids <lock id>, then re-run this script." >&2 ;;
  esac
  echo "Re-running after fixing the cause is safe: finished steps are skipped." >&2
  exit 1
}

_is_not_found() {
  case "$1" in
    *ResourceGroupNotFound*|*ResourceNotFound*|*NotFound*|*"could not be found"*|*"was not found"*|*"does not exist"*|*"Could not find"*) return 0 ;;
  esac
  return 1
}

_run_step() {
  local label="$1" out
  shift
  if out="$("$@" 2>&1)"; then
    echo "    done: $label"
    return 0
  fi
  if _is_not_found "$out"; then
    echo "    already gone: $label"
    return 0
  fi
  _abort_azure "$*" "$out"
}

_list_into() {
  local __var="$1" __label="$2" __out __err
  shift 2
  if __out="$("$@" 2>"$WORK_DIR/err")"; then
    printf -v "$__var" '%s' "$__out"
    echo "$__label" >> "$WORK_DIR/checked"
    return 0
  fi
  __err="$(cat "$WORK_DIR/err")"
  case "$__err" in
    *ResourceGroupNotFound*|*"could not be found"*)
      printf -v "$__var" '%s' ""
      echo "$__label" >> "$WORK_DIR/checked"
      return 0 ;;
  esac
  if [ "$MODE" = "verify" ]; then
    printf -v "$__var" '%s' ""
    printf '%s\n' "$__label" >> "$WORK_DIR/unchecked"
    printf '%s: %s\n' "$__label" "$(printf '%s' "$__err" | head -n 1)" >> "$WORK_DIR/unchecked-reasons"
    return 1
  fi
  _abort_azure "$*" "$__err"
}

_best_effort() {
  local __var="$1" __out
  shift
  __out="$("$@" 2>/dev/null)" || __out=""
  [ "$__out" = "None" ] && __out=""
  printf -v "$__var" '%s' "$__out"
}

_clean_none() {
  [ "$1" = "None" ] && return 0
  printf '%s' "$1"
}

_lower() {
  printf '%s' "${1,,}"
}

_reset_report() {
  : > "$WORK_DIR/checked"
  : > "$WORK_DIR/unchecked"
  : > "$WORK_DIR/unchecked-reasons"
  : > "$WORK_DIR/leftovers"
  : > "$WORK_DIR/seen"
}

########################################
# INVENTORY (read-only)
########################################

_is_hidden_group_name() {
  local name="${1,,}" group="${RESOURCE_GROUP,,}"
  case "$name" in
    "mc_${group}_"*|me_*"_${group}_"*) return 0 ;;
  esac
  return 1
}

_inventory_group() {
  local tag out id node
  _list_into tag "tags of $RESOURCE_GROUP" az group show --name "$RESOURCE_GROUP" --query 'tags."app"' -o tsv
  [ "$(_clean_none "$tag")" = "launchpad" ] && GROUP_OWNED=1
  _list_into tag "tags of $RESOURCE_GROUP (this infrastructure)" \
    az group show --name "$RESOURCE_GROUP" --query "tags.\"launchpad-infra-${INFRA_ID}\"" -o tsv
  [ -n "$(_clean_none "$tag")" ] && CONSENT_TAG=1
  _list_into GROUP_RESOURCES "resources in $RESOURCE_GROUP" \
    az resource list -g "$RESOURCE_GROUP" --query '[].[id,type,name,location]' -o tsv
  # Another Launchpad infrastructure in the same group: never delete the group, its shared access or
  # its other clusters' node groups; only this infrastructure's tagged resources go.
  _list_into OTHER_INFRAS "other Launchpad infrastructures in $RESOURCE_GROUP" \
    az resource list -g "$RESOURCE_GROUP" \
    --query "[?tags.\"launchpad-infra\" != null && tags.\"launchpad-infra\" != '${INFRA_ID}'].id" -o tsv
  if [ -n "$OTHER_INFRAS" ]; then
    SHARED_GROUP=1
    GROUP_OWNED=0
  fi
  _list_into AKS_NODE_GROUPS "AKS clusters in $RESOURCE_GROUP" \
    az aks list -g "$RESOURCE_GROUP" --query "[?tags.\"launchpad-infra\" == '${INFRA_ID}'].nodeResourceGroup" -o tsv
  _list_into VAULT_NAMES "Key Vaults in $RESOURCE_GROUP" az keyvault list -g "$RESOURCE_GROUP" --query '[].name' -o tsv
  _list_into out "storage accounts in $RESOURCE_GROUP" az storage account list -g "$RESOURCE_GROUP" --query '[].name' -o tsv
  if grep -qxF "$STATE_ACCOUNT" <<<"$out"; then
    _best_effort out az storage blob exists --account-name "$STATE_ACCOUNT" --container-name tfstate \
      --name "$STATE_BLOB_NAME" --auth-mode login --query exists -o tsv
    [ "$out" = "true" ] && STATE_BLOB=1
  fi
  _best_effort out az resource list -g "$RESOURCE_GROUP" --resource-type Microsoft.App/managedEnvironments --query '[].id' -o tsv
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    _best_effort node az resource show --ids "$id" --query properties.infrastructureResourceGroup -o tsv
    [ -z "$node" ] || ENV_GROUPS+="$node"$'\n'
  done <<<"$out"
}

# A hidden group is one this group's cluster or environment named (recorded before deletion), or one
# whose name follows the MC_/ME_ pattern AND whose managedBy points into this group: a name alone
# could belong to someone else's cluster when the group name is short.
_inventory_hidden_groups() {
  local all name managed recorded
  _list_into all "resource groups in the subscription" az group list --query '[].[name,managedBy]' -o tsv || return 0
  recorded="${AKS_NODE_GROUPS}"$'\n'"${ENV_GROUPS}"
  while IFS=$'\t' read -r name managed; do
    [ -n "$name" ] || continue
    if grep -qixF "$name" <<<"$recorded"; then
      HIDDEN_GROUPS+="$name"$'\n'
    elif [ "$SHARED_GROUP" = "0" ] && _is_hidden_group_name "$name" && [[ "$(_lower "$managed")" == *"/resourcegroups/$(_lower "$RESOURCE_GROUP")/"* ]]; then
      HIDDEN_GROUPS+="$name"$'\n'
    fi
  done <<<"$all"
}

_inventory_access() {
  [ "$SHARED_GROUP" = "0" ] || return 0
  _list_into APP_IDS "app registration $APP_NAME" \
    az ad app list --display-name "$APP_NAME" --query "[?displayName=='${APP_NAME}'].appId" -o tsv
  _list_into ROLE_IDS "custom role $ROLE_NAME" \
    az role definition list --name "$ROLE_NAME" --custom-role-only true --scope "$SCOPE" --query '[].id' -o tsv
  if [ "$GROUP_EXISTS" = "1" ]; then
    _list_into ASSIGNMENT_IDS "role assignments of $ROLE_NAME on $RESOURCE_GROUP" \
      az role assignment list --scope "$SCOPE" --role "$ROLE_NAME" --query '[].id' -o tsv
  fi
}

_inventory() {
  local exists
  GROUP_EXISTS=0 GROUP_OWNED=0 CONSENT_TAG=0 STATE_BLOB=0 SHARED_GROUP=0 OTHER_INFRAS=""
  GROUP_RESOURCES="" AKS_NODE_GROUPS="" ENV_GROUPS="" HIDDEN_GROUPS="" VAULT_NAMES=""
  TAGGED_RESOURCES="" APP_IDS="" ROLE_IDS="" ASSIGNMENT_IDS=""
  if _list_into exists "resource group $RESOURCE_GROUP" az group exists --name "$RESOURCE_GROUP" && [ "$exists" = "true" ]; then
    GROUP_EXISTS=1
    _inventory_group
  fi
  _list_into TAGGED_RESOURCES "resources tagged launchpad-infra=$INFRA_ID" \
    az resource list --tag "launchpad-infra=${INFRA_ID}" --query '[].[id,type,name,location]' -o tsv
  _inventory_hidden_groups
  _inventory_access
}

_count_lines() {
  grep -c . <<<"$1" || true
}

_vault_matches() {
  local name="$1" vault_id="$2" tag="$3"
  grep -qixF "$name" <<<"$VAULT_NAMES" && return 0
  [ "$(_lower "$tag")" = "$(_lower "$INFRA_ID")" ] && return 0
  case "$(_lower "$vault_id")" in
    *"/resourcegroups/$(_lower "$RESOURCE_GROUP")/"*) return 0 ;;
  esac
  return 1
}

_deleted_vaults() {
  local all line name vault_id tag
  DELETED_VAULTS=""
  _list_into all "soft-deleted Key Vaults" az keyvault list-deleted \
    --query '[].[name,location,properties.scheduledPurgeDate,properties.purgeProtectionEnabled,properties.vaultId,properties.tags."launchpad-infra"]' -o tsv \
    || return 1
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    name="$(cut -f1 <<<"$line")"
    vault_id="$(cut -f5 <<<"$line")"
    tag="$(cut -f6 <<<"$line")"
    if _vault_matches "$name" "$vault_id" "$tag"; then
      DELETED_VAULTS+="$line"$'\n'
    fi
  done <<<"$all"
}

########################################
# PLAN
########################################

_plan_item() {
  PLAN_ITEMS=$((PLAN_ITEMS + 1))
  echo "  - $*"
}

_will_delete_group() {
  [ "$GROUP_EXISTS" = "1" ] && [ "$GROUP_OWNED" = "1" ] && [ "$KEEP_RG" = "0" ]
}

_print_plan() {
  local id type name location group line
  PLAN_ITEMS=0
  echo "This will remove, in this order:"
  if [ "$SHARED_GROUP" = "1" ]; then
    echo "  (Other Launchpad infrastructures use $RESOURCE_GROUP: the group, Launchpad's role and app"
    echo "   registration stay; only this infrastructure's resources are removed.)"
  fi
  echo "Launchpad's access"
  while IFS= read -r id; do
    [ -n "$id" ] && _plan_item "role assignment $id"
  done <<<"$ASSIGNMENT_IDS"
  while IFS= read -r id; do
    [ -n "$id" ] && _plan_item "custom role definition \"$ROLE_NAME\""
  done <<<"$ROLE_IDS"
  while IFS= read -r id; do
    [ -n "$id" ] && _plan_item "app registration $APP_NAME ($id), with its secrets and federated credentials"
  done <<<"$APP_IDS"
  if [ "$TRUST_MODE" = "consent" ]; then
    if [ "${LAUNCHPAD_REMOVE_CONSENT:-0}" = "1" ]; then
      _plan_item "Launchpad's service principal $PLATFORM_CLIENT_ID (LAUNCHPAD_REMOVE_CONSENT=1; revokes consent for the whole tenant)"
    else
      echo "  (Launchpad's own service principal $PLATFORM_CLIENT_ID is kept; set LAUNCHPAD_REMOVE_CONSENT=1 to remove it)"
    fi
  fi
  if [ "$CONSENT_TAG" = "1" ] && ! _will_delete_group; then
    _plan_item "tag launchpad-infra-${INFRA_ID} on $RESOURCE_GROUP"
  fi
  echo "Resources"
  if _will_delete_group; then
    _plan_item "resource group $RESOURCE_GROUP, created by Launchpad's setup script, with ALL $(_count_lines "$GROUP_RESOURCES") resources in it (tagged or not)"
  elif [ "$GROUP_EXISTS" = "1" ]; then
    echo "  (resource group $RESOURCE_GROUP stays; only resources tagged launchpad-infra=${INFRA_ID} are deleted)"
  fi
  while IFS=$'\t' read -r id type name location; do
    [ -n "$id" ] || continue
    _will_delete_group && _in_group "$id" && continue
    _in_hidden_group "$id" && continue
    _plan_item "$type $name ($id)"
  done <<<"$TAGGED_RESOURCES"
  [ "$STATE_BLOB" = "1" ] && ! _will_delete_group && _plan_item "Terraform state blob $STATE_BLOB_NAME in storage account $STATE_ACCOUNT"
  while IFS= read -r group; do
    [ -n "$group" ] && _plan_item "hidden resource group $group (owned by the cluster or environment)"
  done <<<"$HIDDEN_GROUPS"
  echo "Key Vaults"
  while IFS= read -r name; do
    [ -n "$name" ] && _plan_item "purge Key Vault $name once it is soft-deleted (purge-protected vaults are reported, not failed)"
  done <<<"$VAULT_NAMES"
  _deleted_vaults || true
  while IFS= read -r line; do
    [ -n "$line" ] && _plan_item "purge soft-deleted Key Vault $(cut -f1 <<<"$line")"
  done <<<"$DELETED_VAULTS"
}

_in_hidden_group() {
  local group
  while IFS= read -r group; do
    [ -n "$group" ] || continue
    case "$(_lower "$1")" in
      *"/resourcegroups/$(_lower "$group")/"*) return 0 ;;
    esac
  done <<<"$HIDDEN_GROUPS"
  return 1
}

_in_group() {
  case "$(_lower "$1")" in
    "$(_lower "$SCOPE")/"*) return 0 ;;
  esac
  return 1
}

########################################
# REMOVAL
########################################

_retry_group_delete() {
  local name="$1" attempt out=""
  for attempt in 1 2 3 4 5; do
    if out="$(az group delete --name "$name" --yes 2>&1)"; then
      echo "    done: deleted resource group $name"
      return 0
    fi
    if _is_not_found "$out"; then
      echo "    already gone: resource group $name"
      return 0
    fi
    case "$out" in
      *AuthorizationFailed*|*"does not have authorization"*|*ScopeLocked*|*Forbidden*) _abort_azure "az group delete --name $name --yes" "$out" ;;
    esac
    echo "    attempt $attempt/5 failed: $(printf '%s' "$out" | head -n 1)"
    [ "$attempt" = "5" ] || sleep $((RETRY_SLEEP * attempt))
  done
  _abort_azure "az group delete --name $name --yes" "$out"
}

_remove_access() {
  local id
  echo "==> Removing Launchpad's access"
  while IFS= read -r id; do
    [ -n "$id" ] && _run_step "role assignment $id" az role assignment delete --ids "$id"
  done <<<"$ASSIGNMENT_IDS"
  while IFS= read -r id; do
    [ -n "$id" ] && _run_step "custom role $ROLE_NAME" az role definition delete --name "$ROLE_NAME" --scope "$SCOPE"
  done <<<"$ROLE_IDS"
  _remove_app_registrations
  if [ "$TRUST_MODE" = "consent" ] && [ "${LAUNCHPAD_REMOVE_CONSENT:-0}" = "1" ]; then
    _run_step "Launchpad's service principal $PLATFORM_CLIENT_ID" az ad sp delete --id "$PLATFORM_CLIENT_ID"
  fi
  if [ "$CONSENT_TAG" = "1" ] && ! _will_delete_group; then
    _run_step "tag launchpad-infra-${INFRA_ID}" az tag update --resource-id "$SCOPE" --operation Delete --tags "launchpad-infra-${INFRA_ID}"
  fi
}

_remove_app_registrations() {
  local id me owned
  [ -n "$(printf '%s' "$APP_IDS" | tr -d '[:space:]')" ] || return 0
  _best_effort me az ad signed-in-user show --query id -o tsv
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    owned=""
    if [ -n "$me" ]; then
      _best_effort owned az ad app owner list --id "$id" --query "[?id=='$me'].id" -o tsv
    fi
    if [ -z "$owned" ] && [ "${LAUNCHPAD_DELETE_UNOWNED:-0}" != "1" ]; then
      echo "    SKIPPED: app registration $APP_NAME ($id) is not owned by you. Ask its owner to delete it, or re-run with LAUNCHPAD_DELETE_UNOWNED=1." >&2
      continue
    fi
    _run_step "app registration $APP_NAME ($id)" az ad app delete --id "$id"
  done <<<"$APP_IDS"
}

_remove_resources() {
  echo "==> Removing resources"
  if _will_delete_group; then
    _retry_group_delete "$RESOURCE_GROUP"
    return 0
  fi
  [ "$GROUP_EXISTS" = "1" ] || { echo "    resource group $RESOURCE_GROUP is already gone"; return 0; }
  _sweep_tagged_resources
  _remove_state_blob
}

_sweep_tagged_resources() {
  local pass remaining id out="" failures
  for pass in 1 2 3 4 5; do
    remaining="$(az resource list -g "$RESOURCE_GROUP" --tag "launchpad-infra=${INFRA_ID}" --query '[].id' -o tsv 2>"$WORK_DIR/err")" \
      || _abort_azure "az resource list -g $RESOURCE_GROUP --tag launchpad-infra=${INFRA_ID}" "$(cat "$WORK_DIR/err")"
    if [ -z "$(printf '%s' "$remaining" | tr -d '[:space:]')" ]; then
      echo "    no tagged resources left in $RESOURCE_GROUP"
      return 0
    fi
    echo "    pass $pass/5: $(_count_lines "$remaining") tagged resource(s)"
    failures=0
    while IFS= read -r id; do
      [ -n "$id" ] || continue
      if out="$(az resource delete --ids "$id" 2>&1)"; then
        echo "    deleted $id"
      elif _is_not_found "$out"; then
        echo "    already gone: $id"
      else
        case "$out" in
          *AuthorizationFailed*|*"does not have authorization"*|*ScopeLocked*) _abort_azure "az resource delete --ids $id" "$out" ;;
        esac
        failures=$((failures + 1))
        echo "    could not delete yet: $id ($(printf '%s' "$out" | head -n 1))"
      fi
    done <<<"$remaining"
    [ "$failures" = "0" ] || sleep $((RETRY_SLEEP * pass))
  done
  remaining="$(az resource list -g "$RESOURCE_GROUP" --tag "launchpad-infra=${INFRA_ID}" --query '[].id' -o tsv 2>/dev/null || true)"
  [ -z "$(printf '%s' "$remaining" | tr -d '[:space:]')" ] && return 0
  _abort_azure "deleting the tagged resources in $RESOURCE_GROUP (5 passes)" "Still present: $(printf '%s' "$remaining" | tr '\n' ' ')
Last error: $out"
}

_remove_state_blob() {
  local left
  [ "$STATE_BLOB" = "1" ] || return 0
  _run_step "Terraform state blob $STATE_BLOB_NAME" az storage blob delete --account-name "$STATE_ACCOUNT" \
    --container-name tfstate --name "$STATE_BLOB_NAME" --auth-mode login
  _best_effort left az storage blob list --account-name "$STATE_ACCOUNT" --container-name tfstate --auth-mode login --query 'length(@)' -o tsv
  if [ "$left" = "0" ]; then
    _run_step "empty state storage account $STATE_ACCOUNT" az storage account delete --name "$STATE_ACCOUNT" -g "$RESOURCE_GROUP" --yes
  fi
}

_remove_hidden_groups() {
  local group exists
  [ -n "$(printf '%s' "$HIDDEN_GROUPS" | tr -d '[:space:]')" ] || return 0
  echo "==> Removing hidden groups"
  while IFS= read -r group; do
    [ -n "$group" ] || continue
    _best_effort exists az group exists --name "$group"
    if [ "$exists" = "true" ]; then
      _retry_group_delete "$group"
    else
      echo "    already gone: $group"
    fi
  done <<<"$HIDDEN_GROUPS"
}

_purge_vaults() {
  local line name location date protected out
  echo "==> Purging soft-deleted Key Vaults"
  _deleted_vaults
  [ -n "$(printf '%s' "$DELETED_VAULTS" | tr -d '[:space:]')" ] || { echo "    none"; return 0; }
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    name="$(cut -f1 <<<"$line")"
    location="$(cut -f2 <<<"$line")"
    date="$(_clean_none "$(cut -f3 <<<"$line")")"
    protected="$(cut -f4 <<<"$line")"
    if [ "$protected" = "true" ] || [ "$protected" = "True" ]; then
      _say_retained "$name" "$location" "$date" "purge protection is on"
    elif out="$(az keyvault purge --name "$name" --location "$location" 2>&1)"; then
      echo "    done: purged Key Vault $name"
    elif _is_not_found "$out"; then
      echo "    already gone: Key Vault $name"
    else
      _say_retained "$name" "$location" "$date" "$(printf '%s' "$out" | head -n 1)"
    fi
  done <<<"$DELETED_VAULTS"
}

_say_retained() {
  echo "    RETAINED (costs nothing): Key Vault $1 stays soft-deleted: $4"
  echo "      It disappears by itself on ${3:-its scheduled purge date}. To purge it earlier, once allowed:"
  echo "      az keyvault purge --name $1 --location $2"
}

########################################
# VERIFY
########################################

# BEGIN GENERATED COSTS (azure/teardown_costs.json)
_type_cost_per_day() {
  case "$1" in
    microsoft.containerservice/managedclusters) echo 2.40 ;;
    microsoft.compute/virtualmachines) echo 0.25 ;;
    microsoft.compute/virtualmachinescalesets) echo 2.30 ;;
    microsoft.compute/disks) echo 0.05 ;;
    microsoft.network/publicipaddresses) echo 0.12 ;;
    microsoft.network/loadbalancers) echo 0.60 ;;
    microsoft.network/natgateways) echo 1.08 ;;
    microsoft.network/privateendpoints) echo 0.24 ;;
    microsoft.containerregistry/registries) echo 0.17 ;;
    microsoft.dbforpostgresql/flexibleservers) echo 0.45 ;;
    microsoft.dbformysql/flexibleservers) echo 0.45 ;;
    microsoft.cache/redis) echo 0.53 ;;
    microsoft.operationalinsights/workspaces) echo 0.00 ;;
    microsoft.app/managedenvironments) echo 0.00 ;;
    microsoft.app/containerapps) echo 0.00 ;;
    microsoft.keyvault/vaults) echo 0.00 ;;
    microsoft.storage/storageaccounts) echo 0.01 ;;
    microsoft.network/privatednszones) echo 0.02 ;;
    *) echo "" ;;
  esac
}
_type_is_billable() {
  case "$1" in
    microsoft.containerservice/managedclusters) return 0 ;;
    microsoft.compute/virtualmachines) return 0 ;;
    microsoft.compute/virtualmachinescalesets) return 0 ;;
    microsoft.compute/disks) return 0 ;;
    microsoft.network/publicipaddresses) return 0 ;;
    microsoft.network/loadbalancers) return 0 ;;
    microsoft.network/natgateways) return 0 ;;
    microsoft.network/privateendpoints) return 0 ;;
    microsoft.containerregistry/registries) return 0 ;;
    microsoft.dbforpostgresql/flexibleservers) return 0 ;;
    microsoft.dbformysql/flexibleservers) return 0 ;;
    microsoft.cache/redis) return 0 ;;
    microsoft.storage/storageaccounts) return 0 ;;
    microsoft.network/privatednszones) return 0 ;;
    microsoft.network/applicationgateways) return 0 ;;
  esac
  return 1
}
# END GENERATED COSTS

_add_leftover() {
  local kind="$1" id="$2" name="$3" location="$4" billable="$5" usd="$6" owner="$7" status="$8" reason="$9" cmd="${10}"
  printf '%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\x1f%s\n' \
    "$kind" "$id" "$name" "$location" "$billable" "$usd" "$owner" "$status" "$reason" "$cmd" >> "$WORK_DIR/leftovers"
}

_add_resource_leftover() {
  local id="$1" type="$2" name="$3" location="$4" lower cost billable=0 usd=null reason="still exists"
  grep -qixF "$id" "$WORK_DIR/seen" && return 0
  echo "$id" >> "$WORK_DIR/seen"
  lower="$(_lower "$type")"
  cost="$(_type_cost_per_day "$lower")"
  _type_is_billable "$lower" && billable=1
  [ -z "$cost" ] || usd="$cost"
  [ "$billable" = "1" ] && [ "$usd" = "null" ] && reason="billable, price not in the estimate table"
  _add_leftover "azure:$type" "$id" "$name" "$location" "$billable" "$usd" sweep present "$reason" "az resource delete --ids \"$id\""
}

_add_group_leftover() {
  local group="$1" reason="$2" contents id type name location
  _add_leftover "azure:Microsoft.Resources/resourceGroups" "/subscriptions/${SUBSCRIPTION_ID}/resourceGroups/${group}" "$group" "" 0 0 sweep present \
    "$reason" "az group delete --name \"$group\" --yes"
  _list_into contents "resources in $group" az resource list -g "$group" --query '[].[id,type,name,location]' -o tsv || return 0
  while IFS=$'\t' read -r id type name location; do
    [ -n "$id" ] && _add_resource_leftover "$id" "$type" "$name" "$location"
  done <<<"$contents"
}

_collect_leftovers() {
  local id type name location group line vault_name vault_location date protected
  _inventory
  if _will_delete_group; then
    _add_group_leftover "$RESOURCE_GROUP" "created by Launchpad's setup script, still exists"
  fi
  while IFS=$'\t' read -r id type name location; do
    [ -n "$id" ] && _add_resource_leftover "$id" "$type" "$name" "$location"
  done <<<"$TAGGED_RESOURCES"
  while IFS= read -r group; do
    [ -n "$group" ] && _add_group_leftover "$group" "hidden group of the deleted cluster or environment"
  done <<<"$HIDDEN_GROUPS"
  if _deleted_vaults; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      vault_name="$(cut -f1 <<<"$line")"
      vault_location="$(cut -f2 <<<"$line")"
      date="$(_clean_none "$(cut -f3 <<<"$line")")"
      protected="$(cut -f4 <<<"$line")"
      _add_leftover "azure:Microsoft.KeyVault/deletedVaults" "$vault_name" "$vault_name" "$vault_location" 0 0 sweep retained \
        "soft-deleted, costs nothing${date:+, purges itself on $date}$([ "$protected" = "true" ] && echo ', purge protection is on')" \
        "az keyvault purge --name \"$vault_name\" --location \"$vault_location\""
    done <<<"$DELETED_VAULTS"
  fi
  [ "$STATE_BLOB" = "1" ] && ! _will_delete_group && _add_leftover "azure:Microsoft.Storage/storageAccounts/blobServices/containers/blobs" \
    "$STATE_BLOB_NAME" "$STATE_BLOB_NAME" "" 0 0 sweep present "Terraform state blob still exists in $STATE_ACCOUNT" \
    "az storage blob delete --account-name $STATE_ACCOUNT --container-name tfstate --name \"$STATE_BLOB_NAME\" --auth-mode login"
  while IFS= read -r id; do
    [ -n "$id" ] && _add_leftover "azure:Microsoft.AzureActiveDirectory/applications" "$id" "$APP_NAME" "" 0 0 access present \
      "Launchpad's app registration still exists" "az ad app delete --id \"$id\""
  done <<<"$APP_IDS"
  while IFS= read -r id; do
    [ -n "$id" ] && _add_leftover "azure:Microsoft.Authorization/roleDefinitions" "$id" "$ROLE_NAME" "" 0 0 access present \
      "Launchpad's custom role still exists" "az role definition delete --name \"$ROLE_NAME\" --scope \"$SCOPE\""
  done <<<"$ROLE_IDS"
  while IFS= read -r id; do
    [ -n "$id" ] && _add_leftover "azure:Microsoft.Authorization/roleAssignments" "$id" "$ROLE_NAME" "" 0 0 access present \
      "Launchpad's role assignment still exists" "az role assignment delete --ids \"$id\""
  done <<<"$ASSIGNMENT_IDS"
  if [ "$CONSENT_TAG" = "1" ] && ! _will_delete_group; then
    _add_leftover "azure:Microsoft.Resources/tags" "launchpad-infra-${INFRA_ID}" "launchpad-infra-${INFRA_ID}" "" 0 0 access present \
      "consent tag still on $RESOURCE_GROUP" \
      "az tag update --resource-id \"$SCOPE\" --operation Delete --tags \"launchpad-infra-${INFRA_ID}\""
  fi
}

_json_escape() {
  printf '%s' "$1" | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

_json_number() {
  case "$1" in
    ""|null) printf 'null' ;;
    *) printf '%s' "$1" ;;
  esac
}

_json_string_list() {
  local first=1 line
  printf '['
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    [ "$first" = "1" ] || printf ','
    first=0
    printf '"%s"' "$(_json_escape "$line")"
  done < "$1"
  printf ']'
}

_total_usd() {
  awk -F"$(printf '\037')" '$6 != "null" && $6 != "" { total += $6 } END { printf "%.2f", total }' "$WORK_DIR/leftovers"
}

_billable_present_count() {
  awk -F"$(printf '\037')" '$5 == 1 && $8 == "present" { n++ } END { print n + 0 }' "$WORK_DIR/leftovers"
}

_emit_json() {
  local ok="$1" first=1 kind id name location billable usd owner status reason cmd
  printf '{"ok":%s,"leftovers":[' "$ok"
  while IFS=$'\x1f' read -r kind id name location billable usd owner status reason cmd; do
    [ -n "$kind" ] || continue
    [ "$first" = "1" ] || printf ','
    first=0
    printf '{"kind":"%s","id":"%s","name":"%s","location":"%s","billable":%s,"usd_per_day":%s,"owner":"%s","status":"%s","reason":"%s","manual_commands":["%s"]}' \
      "$(_json_escape "$kind")" "$(_json_escape "$id")" "$(_json_escape "$name")" "$(_json_escape "$location")" \
      "$([ "$billable" = "1" ] && echo true || echo false)" "$(_json_number "$usd")" "$owner" "$status" \
      "$(_json_escape "$reason")" "$(_json_escape "$cmd")"
  done < "$WORK_DIR/leftovers"
  printf '],"usd_per_day_total":%s,"checked_scopes":%s,"unchecked_scopes":%s,"checked_at":"%s","checker":"customer_script"}\n' \
    "$(_total_usd)" "$(_json_string_list "$WORK_DIR/checked")" "$(_json_string_list "$WORK_DIR/unchecked")" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}

_print_leftovers() {
  local kind id name location billable usd owner status reason cmd tag
  while IFS=$'\x1f' read -r kind id name location billable usd owner status reason cmd; do
    [ -n "$kind" ] || continue
    if [ "$billable" = "1" ]; then
      tag="COSTS ~\$$( [ "$usd" = "null" ] && echo '?' || echo "$usd" )/day"
    elif [ "$status" = "retained" ]; then
      tag="retained, free"
    else
      tag="free"
    fi
    _say "  [$tag] $kind  $name${location:+ ($location)}"
    _say "      $reason"
    _say "      remove with: $cmd"
  done < "$WORK_DIR/leftovers"
}

_report_and_exit() {
  local billable_count unchecked_count total ok=false code line
  _collect_leftovers
  billable_count="$(_billable_present_count)"
  unchecked_count="$(grep -c . "$WORK_DIR/unchecked" || true)"
  total="$(_total_usd)"
  if [ "$billable_count" != "0" ]; then
    code=2
  elif [ "$unchecked_count" != "0" ]; then
    code=3
  else
    code=0
    ok=true
  fi
  if [ "$JSON" = "1" ]; then
    _emit_json "$ok"
    exit "$code"
  fi
  if [ -s "$WORK_DIR/leftovers" ]; then
    echo "Still there:"
    _print_leftovers
  fi
  if [ "$unchecked_count" != "0" ]; then
    echo "Could not check:"
    while IFS= read -r line; do
      [ -n "$line" ] && echo "  - $line"
    done < "$WORK_DIR/unchecked-reasons"
  fi
  echo ""
  case "$code" in
    0) echo "RESULT: nothing billable left"
       [ -s "$WORK_DIR/leftovers" ] || echo "Nothing left: Launchpad is removed from resource group $RESOURCE_GROUP." ;;
    2) echo "RESULT: billable resources remain (~\$${total}/day)"
       echo "Run the 'remove with' commands above, or re-run this script." ;;
    3) echo "RESULT: could not check everything"
       echo "Fix the permission or outage above and re-run: nothing can be called clean until every check passes." ;;
  esac
  exit "$code"
}

main "$@"
