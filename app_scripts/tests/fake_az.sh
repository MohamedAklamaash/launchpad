#!/bin/bash
# Stand-in `az` for test_gcp_azure_scripts.sh. Not shipped to customers.
# State lives in $FAKE_AZ_STATE; every call's arguments are appended to calls.log.
#   FAKE_AZ_LOGGED_OUT=1          `az account show` fails
#   FAKE_AZ_SUBSCRIPTION          active subscription (default 11111111-2222-3333-4444-555555555555)
#   FAKE_AZ_PROPAGATION_FAILS=N   first N role assignment creates fail with RoleDefinitionDoesNotExist
#   FAKE_AZ_DENY=<text>           fail calls whose args contain <text> with AuthorizationFailed
#   FAKE_AZ_FOREIGN_APP=1         an app with the script's display name exists, owned by someone else
#   FAKE_AZ_DUPLICATE_APP=1       two apps share the script's display name
#   FAKE_AZ_CONSENTED=1           admin consent already created the service principal
#   Teardown state (all under $FAKE_AZ_STATE; the test seeds them):
#     group (resource group name), rg-tags (key=value lines), hidden-groups, managed-by, resources.tsv
#     (id, type, name, location, resource group, tag), aks-node-groups, vaults, deleted-vaults.tsv,
#     storage-accounts, blobs, env-infra-group
#   FAKE_AZ_GROUP_DELETE_FAILS=N  first N `group delete` calls fail with a transient error
#   FAKE_AZ_PURGE_PROTECTED=1     vaults soft-deleted from now on have purge protection
#   FAKE_AZ_LIST_FAILS=<text>     fail calls whose args contain <text> with ServiceUnavailable
#   federated credentials: the last one written is kept in fic.json; `list` prints issuer<TAB>subject<TAB>audiences
set -u
S="$FAKE_AZ_STATE"
mkdir -p "$S/creds"
[ "${FAKE_AZ_CONSENTED:-0}" = 1 ] && touch "$S/sp"
printf '%s\n' "$*" >> "$S/calls.log"
args="$*"
SUB="$(cat "$S/current-sub" 2>/dev/null || echo "${FAKE_AZ_SUBSCRIPTION:-11111111-2222-3333-4444-555555555555}")"
APP_ID="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SP_ID="99999999-8888-7777-6666-555555555555"
ME_ID="12121212-3434-5656-7878-909090909090"
if [ -n "${FAKE_AZ_DENY:-}" ] && [[ "$args" == *"$FAKE_AZ_DENY"* ]]; then
  echo "(AuthorizationFailed) The client does not have authorization to perform action" >&2
  exit 1
fi
if [ -n "${FAKE_AZ_LIST_FAILS:-}" ] && [[ "$args" == *"$FAKE_AZ_LIST_FAILS"* ]]; then
  echo "(ServiceUnavailable) The service is temporarily unavailable" >&2
  exit 1
fi
lc() { printf '%s' "${1,,}"; }
soft_delete_vault() {
  local name="$1" rg="${2:-}" protected=false
  [ "${FAKE_AZ_PURGE_PROTECTED:-0}" = 1 ] && protected=true
  printf '%s\teastus\t2027-03-16T00:00:00Z\t%s\t/subscriptions/%s/resourceGroups/%s/providers/Microsoft.KeyVault/vaults/%s\tNone\n' \
    "$name" "$protected" "$SUB" "$rg" "$name" >> "$S/deleted-vaults.tsv"
  grep -vxF "$name" "$S/vaults" > "$S/vaults.tmp" 2>/dev/null || true; mv "$S/vaults.tmp" "$S/vaults"
}
opt() {
  local name="$1"; shift
  while [ $# -gt 0 ]; do
    case "$1" in
      "$name") echo "$2"; return ;;
      "$name="*) echo "${1#"$name="}"; return ;;
    esac
    shift
  done
}
case "$1 $2" in
  "account show")
    [ "${FAKE_AZ_LOGGED_OUT:-0}" = 1 ] && { echo "Please run 'az login'" >&2; exit 1; }
    case "$(opt --query "$@")" in
      id) echo "$SUB" ;;
      tenantId) echo "22222222-3333-4444-5555-666666666666" ;;
      user.name) echo "owner@example.com" ;;
      *) echo "{}" ;;
    esac ;;
  "account set")
    s="$(opt --subscription "$@")"
    [ "$s" = "${FAKE_AZ_SUBSCRIPTION:-11111111-2222-3333-4444-555555555555}" ] || [ "$s" = "${FAKE_AZ_OTHER_SUBSCRIPTION:-}" ] || exit 1
    echo "$s" > "$S/current-sub" ;;
  "tag update")
    t="$(opt --tags "$@")"; echo "$t" >> "$S/tags"; opt --resource-id "$@" >> "$S/tag-scopes"
    if [ "$(opt --operation "$@")" = Delete ]; then
      { grep -v "^${t%%=*}=" "$S/rg-tags" 2>/dev/null || true; } > "$S/rg-tags.tmp"; mv "$S/rg-tags.tmp" "$S/rg-tags"
    else
      { grep -v "^${t%%=*}=" "$S/rg-tags" 2>/dev/null || true; echo "$t"; } > "$S/rg-tags.tmp"; mv "$S/rg-tags.tmp" "$S/rg-tags"
    fi ;;
  "group show")
    [ -f "$S/group" ] || exit 1
    key="$(opt --query "$@" | sed -n 's/^tags\."\(.*\)"$/\1/p')"
    sed -n "s/^${key}=//p" "$S/rg-tags" 2>/dev/null || true ;;
  "group exists")
    n="$(opt --name "$@")"
    if grep -qixF "$n" "$S/hidden-groups" 2>/dev/null || { [ -f "$S/group" ] && { [ ! -s "$S/group" ] || [ "$(lc "$(cat "$S/group")")" = "$(lc "$n")" ]; }; }; then
      echo true
    else
      echo false
    fi ;;
  "group create") touch "$S/group" ;;
  "group list")
    # name <TAB> managedBy; managed-by holds "group<TAB>resource id" lines for hidden groups.
    if [ -s "$S/group" ]; then printf '%s\t\n' "$(cat "$S/group")"; fi
    while IFS= read -r h; do
      [ -n "$h" ] && printf '%s\t%s\n' "$h" "$(awk -F'\t' -v n="$h" '$1 == n { print $2 }' "$S/managed-by" 2>/dev/null)"
    done < <(cat "$S/hidden-groups" 2>/dev/null || true) ;;
  "group delete")
    n="$(opt --name "$@")"
    c=$(( $(cat "$S/group-delete-calls" 2>/dev/null || echo 0) + 1 )); echo "$c" > "$S/group-delete-calls"
    if [ "$c" -le "${FAKE_AZ_GROUP_DELETE_FAILS:-0}" ]; then echo "(InternalServerError) transient failure deleting $n" >&2; exit 1; fi
    if grep -qixF "$n" "$S/hidden-groups" 2>/dev/null; then
      grep -vixF "$n" "$S/hidden-groups" > "$S/hidden.tmp" || true; mv "$S/hidden.tmp" "$S/hidden-groups"
      awk -F'\t' -v g="$(lc "$n")" 'tolower($5) != g' "$S/resources.tsv" > "$S/resources.tmp" 2>/dev/null || true; mv "$S/resources.tmp" "$S/resources.tsv"
    elif [ -f "$S/group" ] && { [ ! -s "$S/group" ] || [ "$(lc "$(cat "$S/group")")" = "$(lc "$n")" ]; }; then
      while IFS= read -r v; do [ -n "$v" ] && soft_delete_vault "$v" "$n"; done < "$S/vaults" 2>/dev/null || true
      rm -f "$S/group" "$S/rg-tags" "$S/storage-accounts" "$S/blobs" "$S/aks-node-groups"
      awk -F'\t' -v g="$(lc "$n")" 'tolower($5) != g' "$S/resources.tsv" > "$S/resources.tmp" 2>/dev/null || true; mv "$S/resources.tmp" "$S/resources.tsv"
    else
      echo "(ResourceGroupNotFound) Resource group '$n' could not be found." >&2; exit 1
    fi
    echo "group-deleted $n" >> "$S/ops.log" ;;
  "resource list")
    g="$(lc "$(opt --resource-group "$@")")"; [ -n "$g" ] || g="$(lc "$(opt -g "$@")")"
    tg="$(opt --tag "$@")"; rt="$(lc "$(opt --resource-type "$@")")"
    [ -z "$g" ] || [ -f "$S/group" ] || grep -qixF "$g" "$S/hidden-groups" 2>/dev/null || { echo "(ResourceGroupNotFound) Resource group could not be found." >&2; exit 1; }
    if [[ "$args" == *'launchpad-infra" != null'* ]]; then
      mine="$(sed -n "s/.*!= '\([^']*\)'.*/\1/p" <<<"$args")"
      awk -F'\t' -v g="$g" -v me="launchpad-infra=$mine" \
        '(g == "" || tolower($5) == g) && $6 ~ /^launchpad-infra=/ && $6 != me { print $1 }' "$S/resources.tsv" 2>/dev/null || true
      exit 0
    fi
    awk -F'\t' -v g="$g" -v tg="$tg" -v rt="$rt" -v ids="$([[ "$args" == *"[].id"* ]] && echo 1 || echo 0)" \
      '(g == "" || tolower($5) == g) && (tg == "" || $6 == tg) && (rt == "" || tolower($2) == rt) { if (ids == 1) print $1; else print $1 "\t" $2 "\t" $3 "\t" $4 }' \
      "$S/resources.tsv" 2>/dev/null || true ;;
  "resource show") cat "$S/env-infra-group" 2>/dev/null || true ;;
  "resource delete")
    id="$(opt --ids "$@")"
    row="$(awk -F'\t' -v id="$id" '$1 == id' "$S/resources.tsv" 2>/dev/null)"
    [ -n "$row" ] || { echo "(ResourceNotFound) The resource '$id' could not be found." >&2; exit 1; }
    type="$(lc "$(cut -f2 <<<"$row")")"
    if [ "$type" = "microsoft.network/virtualnetworks" ] && grep -q . < <(awk -F'\t' 'tolower($2) == "microsoft.network/privateendpoints"' "$S/resources.tsv"); then
      echo "(InUseSubnetCannotBeDeleted) Subnet is in use by a private endpoint." >&2; exit 1
    fi
    [ "$type" != "microsoft.keyvault/vaults" ] || soft_delete_vault "$(cut -f3 <<<"$row")" "$(cut -f5 <<<"$row")"
    awk -F'\t' -v id="$id" '$1 != id' "$S/resources.tsv" > "$S/resources.tmp"; mv "$S/resources.tmp" "$S/resources.tsv"
    echo "resource-deleted $id" >> "$S/ops.log" ;;
  "aks list") if [ -f "$S/group" ]; then cat "$S/aks-node-groups" 2>/dev/null || true; fi ;;
  "keyvault list") cat "$S/vaults" 2>/dev/null || true ;;
  "keyvault list-deleted") cat "$S/deleted-vaults.tsv" 2>/dev/null || true ;;
  "keyvault purge")
    n="$(opt --name "$@")"
    row="$(awk -F'\t' -v n="$n" '$1 == n' "$S/deleted-vaults.tsv" 2>/dev/null)"
    [ -n "$row" ] || { echo "(ResourceNotFound) Deleted vault '$n' could not be found." >&2; exit 1; }
    if [ "$(cut -f4 <<<"$row")" = true ]; then
      echo "(ActionNotAllowed) Operation 'purge' is not allowed: vault '$n' has purge protection enabled." >&2; exit 1
    fi
    awk -F'\t' -v n="$n" '$1 != n' "$S/deleted-vaults.tsv" > "$S/deleted.tmp"; mv "$S/deleted.tmp" "$S/deleted-vaults.tsv"
    echo "vault-purged $n" >> "$S/ops.log" ;;
  "storage account")
    case "$3" in
      list) cat "$S/storage-accounts" 2>/dev/null || true ;;
      delete) grep -vxF "$(opt --name "$@")" "$S/storage-accounts" > "$S/sa.tmp" || true; mv "$S/sa.tmp" "$S/storage-accounts"; echo "storage-account-deleted $(opt --name "$@")" >> "$S/ops.log" ;;
    esac ;;
  "storage blob")
    key="$(opt --account-name "$@")/$(opt --name "$@")"
    case "$3" in
      exists) if grep -qxF "$key" "$S/blobs" 2>/dev/null; then echo true; else echo false; fi ;;
      delete)
        grep -qxF "$key" "$S/blobs" 2>/dev/null || { echo "(BlobNotFound) The specified blob does not exist." >&2; exit 1; }
        grep -vxF "$key" "$S/blobs" > "$S/blobs.tmp" || true; mv "$S/blobs.tmp" "$S/blobs"; echo "blob-deleted $key" >> "$S/ops.log" ;;
      list) grep -c "^$(opt --account-name "$@")/" "$S/blobs" 2>/dev/null || true ;;
    esac ;;
  "provider register") : ;;
  "role definition")
    case "$3" in
      list)
        [ -f "$S/role.json" ] || exit 0
        case "$(opt --query "$@")" in
          *permissions*) python3 -c 'import json,sys; print("\t".join(json.load(open(sys.argv[1]))["Actions"]))' "$S/role.json" ;;
          *) echo "/roles/launchpad-deployer" ;;
        esac ;;
      create|update) f="$(opt --role-definition "$@")"; cp "${f#@}" "$S/role.json"; echo "$3" >> "$S/role-ops" ;;
      delete) rm -f "$S/role.json"; echo "role-deleted" >> "$S/ops.log" ;;
    esac ;;
  "ad app")
    case "$3" in
      list)
        if [ "${FAKE_AZ_FOREIGN_APP:-0}" = 1 ] || [ "${FAKE_AZ_DUPLICATE_APP:-0}" = 1 ]; then echo "$APP_ID"; fi
        if [ "${FAKE_AZ_DUPLICATE_APP:-0}" = 1 ]; then echo "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"; fi
        if [ "${FAKE_AZ_FOREIGN_APP:-0}" != 1 ] && [ "${FAKE_AZ_DUPLICATE_APP:-0}" != 1 ] && [ -f "$S/app" ]; then echo "$APP_ID"; fi ;;
      create) touch "$S/app"; echo "$APP_ID" ;;
      delete) rm -f "$S/app" "$S/sp"; echo "app-deleted $(opt --id "$@")" >> "$S/ops.log" ;;
      owner) [ -f "$S/app" ] && [ "${FAKE_AZ_FOREIGN_APP:-0}" != 1 ] && echo "$ME_ID" ;;
      federated-credential)
        case "$4" in
          list) cat "$S/fic" 2>/dev/null || true ;;
          create|update)
            f="$(opt --parameters "$@")"; cp "${f#@}" "$S/fic.json"; echo "$4" >> "$S/fic-ops"
            python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("\t".join([d["issuer"], d["subject"], ",".join(d["audiences"])]))' "$S/fic.json" > "$S/fic" ;;
        esac ;;
      credential)
        case "$4" in
          list) cat "$S/creds/keys" 2>/dev/null || true ;;
          delete) k="$(opt --key-id "$@")"; grep -vxF "$k" "$S/creds/keys" > "$S/creds/tmp" || true; mv "$S/creds/tmp" "$S/creds/keys"; echo "$k" >> "$S/creds/deleted" ;;
          reset) n=$(( $(cat "$S/creds/count" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$S/creds/count"
                 echo "key-$n" >> "$S/creds/keys"; echo "S3cr3t+Value/$n=" ;;
        esac ;;
    esac ;;
  "ad signed-in-user") echo "$ME_ID" ;;
  "ad sp")
    case "$3" in
      show) [ -f "$S/sp" ] && echo "$SP_ID" || exit 1 ;;
      create) touch "$S/sp"; echo "$SP_ID" ;;
      delete) rm -f "$S/sp"; echo "sp-deleted $(opt --id "$@")" >> "$S/ops.log" ;;
    esac ;;
  "role assignment")
    case "$3" in
      list)
        [ -f "$S/assignment" ] || exit 0
        case "$(opt --query "$@")" in
          *condition*) printf '/assignments/1\t%s\n' "$(cat "$S/assignment-condition" 2>/dev/null)" ;;
          *) echo "/assignments/1" ;;
        esac ;;
      create)
        n=$(( $(cat "$S/assign-attempts" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$S/assign-attempts"
        if [ "$n" -le "${FAKE_AZ_PROPAGATION_FAILS:-0}" ]; then echo "(RoleDefinitionDoesNotExist) not yet" >&2; exit 1; fi
        opt --scope "$@" > "$S/assignment"
        opt --condition "$@" > "$S/assignment-condition"; opt --condition-version "$@" > "$S/assignment-condition-version" ;;
      delete) rm -f "$S/assignment" "$S/assignment-condition"; echo deleted >> "$S/assignment-ops"; echo "assignment-deleted" >> "$S/ops.log" ;;
    esac ;;
  *) echo "fake_az: unhandled: $*" >&2; exit 2 ;;
esac
