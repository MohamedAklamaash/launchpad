#!/bin/bash
# Stand-in `gcloud` for test_gcp_azure_scripts.sh. Not shipped to customers.
# State lives in $FAKE_GCLOUD_STATE; every call is appended to $FAKE_GCLOUD_STATE/calls.log.
#   FAKE_GCLOUD_LOGGED_OUT=1   no active account
#   FAKE_GCLOUD_PROJECT        active project (default: demo-proj)
#   FAKE_GCLOUD_DENY=<subcmd>  fail calls whose args contain <subcmd> with PERMISSION_DENIED
set -u
S="$FAKE_GCLOUD_STATE"
mkdir -p "$S/sa" "$S/roles"
printf '%s\n' "$*" >> "$S/calls.log"
args="$*"
if [ -n "${FAKE_GCLOUD_DENY:-}" ] && [[ "$args" == *"$FAKE_GCLOUD_DENY"* ]]; then
  echo "ERROR: (gcloud) PERMISSION_DENIED: caller does not have permission" >&2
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
  "auth list") [ "${FAKE_GCLOUD_LOGGED_OUT:-0}" = 1 ] || echo "owner@example.com" ;;
  "config get-value") echo "${FAKE_GCLOUD_PROJECT:-demo-proj}" ;;
  "projects describe")
    [ "$3" = "${FAKE_GCLOUD_PROJECT:-demo-proj}" ] || { echo "ERROR: not found" >&2; exit 1; }
    echo "123456789012" ;;
  "services enable") : ;;
  "iam service-accounts")
    case "$3" in
      describe) [ -f "$S/sa/$4" ] || exit 1; cat "$S/sa/$4" ;;
      create) touch "$S/sa/$4@${FAKE_GCLOUD_PROJECT:-demo-proj}.iam.gserviceaccount.com" ;;
      update) [ -f "$S/sa/$4" ] || exit 1; opt --description "$@" > "$S/sa/$4" ;;
      add-iam-policy-binding) echo "$4 $(opt --member "$@") $(opt --role "$@")" >> "$S/sa-bindings" ;;
    esac ;;
  "projects get-iam-policy")
    # $S/roles/<member> holds one binding per line: "role" or "role<TAB>condition title".
    filter="$(opt --filter "$@")"; member="${filter#bindings.members:}"
    cat "$S/roles/$member" 2>/dev/null || true ;;
  "projects add-iam-policy-binding")
    member="$(opt --member "$@")"; role="$(opt --role "$@")"; line="$role"
    cond="$(opt --condition-from-file "$@")"
    if [ -n "$cond" ]; then
      title="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["title"])' "$cond")" || exit 1
      cp "$cond" "$S/condition-$(printf '%s' "$role" | tr '/' '_').json"
      line="$role"$'\t'"$title"
    fi
    grep -qxF "$line" "$S/roles/$member" 2>/dev/null || echo "$line" >> "$S/roles/$member" ;;
  "projects remove-iam-policy-binding")
    member="$(opt --member "$@")"; role="$(opt --role "$@")"
    awk -F'\t' -v r="$role" '$1 != r' "$S/roles/$member" > "$S/roles/tmp" || true; mv "$S/roles/tmp" "$S/roles/$member" ;;
  "iam roles")
    case "$3" in
      describe) [ -f "$S/custom-role-$4" ] || exit 1; echo "" ;;
      create) [ ! -f "$S/custom-role-$4" ] || exit 1; opt --permissions "$@" > "$S/custom-role-$4"; echo "create $4" >> "$S/custom-role-ops" ;;
      update) [ -f "$S/custom-role-$4" ] || exit 1; opt --permissions "$@" > "$S/custom-role-$4"; echo "update $4" >> "$S/custom-role-ops" ;;
    esac ;;
  *) echo "fake_gcloud: unhandled: $*" >&2; exit 2 ;;
esac
