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
    { grep -v "^${t%%=*}=" "$S/rg-tags" 2>/dev/null || true; echo "$t"; } > "$S/rg-tags.tmp"; mv "$S/rg-tags.tmp" "$S/rg-tags" ;;
  "group show")
    [ -f "$S/group" ] || exit 1
    key="$(opt --query "$@" | sed -n 's/^tags\."\(.*\)"$/\1/p')"
    sed -n "s/^${key}=//p" "$S/rg-tags" 2>/dev/null || true ;;
  "group exists") [ -f "$S/group" ] && echo true || echo false ;;
  "group create") touch "$S/group" ;;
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
    esac ;;
  "ad app")
    case "$3" in
      list)
        if [ "${FAKE_AZ_FOREIGN_APP:-0}" = 1 ] || [ "${FAKE_AZ_DUPLICATE_APP:-0}" = 1 ]; then echo "$APP_ID"; fi
        if [ "${FAKE_AZ_DUPLICATE_APP:-0}" = 1 ]; then echo "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"; fi
        if [ "${FAKE_AZ_FOREIGN_APP:-0}" != 1 ] && [ "${FAKE_AZ_DUPLICATE_APP:-0}" != 1 ] && [ -f "$S/app" ]; then echo "$APP_ID"; fi ;;
      create) touch "$S/app"; echo "$APP_ID" ;;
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
      delete) rm -f "$S/assignment" "$S/assignment-condition"; echo deleted >> "$S/assignment-ops" ;;
    esac ;;
  *) echo "fake_az: unhandled: $*" >&2; exit 2 ;;
esac
