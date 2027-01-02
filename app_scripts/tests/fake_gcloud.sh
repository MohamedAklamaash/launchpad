#!/bin/bash
set -u
S="$FAKE_GCLOUD_STATE"
mkdir -p "$S/sa" "$S/roles" "$S/providers"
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
      remove-iam-policy-binding) l="$4 $(opt --member "$@") $(opt --role "$@")"; { grep -vxF "$l" "$S/sa-bindings" || true; } > "$S/sa-b.tmp"; mv "$S/sa-b.tmp" "$S/sa-bindings" ;;
      get-iam-policy) grep "^$4 " "$S/sa-bindings" 2>/dev/null | cut -d' ' -f2 || true ;;
      delete) [ -f "$S/sa/$4" ] || exit 1; rm "$S/sa/$4" ;;
    esac ;;
  "projects get-iam-policy")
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
      delete) [ -f "$S/custom-role-$4" ] || exit 1; rm "$S/custom-role-$4" ;;
    esac ;;
  "iam workload-identity-pools")
    if [ "$3" = providers ]; then
      id="$5"
      case "$4" in
        describe) [ -f "$S/providers/$id" ] || exit 1; cat "$S/providers/$id" ;;
        create-oidc) [ ! -f "$S/providers/$id" ] || exit 1; echo ACTIVE > "$S/providers/$id"; printf '%s\n' "$*" > "$S/providers/$id.args"; echo "create $id" >> "$S/provider-ops" ;;
        update-oidc) [ "$(cat "$S/providers/$id" 2>/dev/null)" = ACTIVE ] || exit 1; printf '%s\n' "$*" > "$S/providers/$id.args"; echo "update $id" >> "$S/provider-ops" ;;
        undelete) [ "$(cat "$S/providers/$id" 2>/dev/null)" = DELETED ] || exit 1; echo ACTIVE > "$S/providers/$id"; echo "undelete $id" >> "$S/provider-ops" ;;
        delete) [ -f "$S/providers/$id" ] || exit 1; echo DELETED > "$S/providers/$id" ;;
        list) [ "${FAKE_GCLOUD_PROVIDERS_LIST_FAILS:-0}" = 1 ] && { echo "ERROR: PERMISSION_DENIED" >&2; exit 1; }
              for f in "$S"/providers/*; do case "$f" in *.args|*'*') ;; *) [ "$(cat "$f")" = ACTIVE ] && basename "$f" ;; esac; done ;;
      esac
    else
      case "$3" in
        describe) [ -f "$S/pool" ] || exit 1; cat "$S/pool" ;;
        create) [ ! -f "$S/pool" ] || exit 1; echo ACTIVE > "$S/pool"; echo create >> "$S/pool-ops" ;;
        undelete) [ "$(cat "$S/pool" 2>/dev/null)" = DELETED ] || exit 1; echo ACTIVE > "$S/pool"; echo undelete >> "$S/pool-ops" ;;
        delete) [ -f "$S/pool" ] || exit 1; echo DELETED > "$S/pool" ;;
      esac
    fi ;;
  "storage buckets")
    case "$3" in
      describe)
        [ "${FAKE_GCLOUD_BUCKET_TAKEN:-0}" = 1 ] && { echo "ERROR: HTTPError 403: caller does not have storage.buckets.get access" >&2; exit 1; }
        b="${4#gs://}"; [ -f "$S/buckets/$b" ] || { echo "ERROR: HTTPError 404: bucket not found" >&2; exit 1; }
        case "$*" in *projectNumber*) echo "${FAKE_GCLOUD_BUCKET_OWNER:-123456789012}" ;; *) cat "$S/buckets/$b" ;; esac ;;
      create) mkdir -p "$S/buckets"; printf '%s\n' "$*" > "$S/buckets/${4#gs://}" ;;
      update) echo "$*" >> "$S/bucket-updates" ;;
      add-iam-policy-binding) echo "$4 $(opt --member "$@") $(opt --role "$@")" >> "$S/bucket-bindings" ;;
    esac ;;
  "billing projects")
    [ "${FAKE_GCLOUD_BILLING:-True}" = unreadable ] && exit 1
    echo "${FAKE_GCLOUD_BILLING:-True}" ;;
  "resource-manager org-policies")
    case "$3 $4" in
      "describe constraints/iam.workloadIdentityPoolProviders") printf '%s\n' "${FAKE_GCLOUD_ORG_WIF:-constraint: constraints/iam.workloadIdentityPoolProviders}" ;;
      "describe constraints/gcp.resourceLocations") printf '%s\n' "${FAKE_GCLOUD_ORG_LOCATIONS:-constraint: constraints/gcp.resourceLocations}" ;;
    esac ;;
  "services list") printf '%s\n' ${FAKE_GCLOUD_ENABLED_APIS:-compute.googleapis.com} ;;
  "services disable") : ;;
  "storage ls")
    path="$S/objects/${3#gs://}"
    if [ -d "$path" ] && [ -n "$(ls -A "$path")" ]; then find "$path" -type f | sed "s#^$S/objects/#gs://#"
    else echo "ERROR: (gcloud.storage.ls) One or more URLs matched no objects." >&2; exit 1; fi ;;
  "storage rm")
    target="${4#gs://}"; [ "$3" = --recursive ] || target="${3#gs://}"
    target="${target%/}"
    case "$target" in
      */*) [ -e "$S/objects/$target" ] || { echo "ERROR: 404 not found" >&2; exit 1; }; rm -rf "$S/objects/$target" ;;
      *) [ -f "$S/buckets/$target" ] || { echo "ERROR: 404 bucket not found" >&2; exit 1; }; rm -rf "$S/buckets/$target" "$S/objects/$target" ;;
    esac ;;
  *)
    words=(); verb=""; name=""
    for a in "$@"; do
      case "$a" in list|describe|delete|patch) verb="$a" ;; esac
      [ -n "$verb" ] && break
      words+=("$a")
    done
    [ -n "$verb" ] || { echo "fake_gcloud: unhandled: $*" >&2; exit 2; }
    type="$(IFS=-; echo "${words[*]}")"
    for ((i = 1; i <= $#; i++)); do [ "${!i}" = "$verb" ] && { j=$((i + 1)); name="${!j:-}"; break; }; done
    case "$name" in --*) name="" ;; esac
    dir="$S/res/$type"; mkdir -p "$dir"
    val() { sed -n "s/^$1=//p" "$2" | head -1; }
    case "$verb" in
      list)
        if [ -n "${FAKE_GCLOUD_LIST_FAILS:-}" ] && [[ "$args" == *"$FAKE_GCLOUD_LIST_FAILS"* ]]; then
          echo "ERROR: (gcloud) PERMISSION_DENIED: list denied" >&2; exit 1; fi
        if [ -n "${FAKE_GCLOUD_API_OFF:-}" ] && [[ "$args" == *"$FAKE_GCLOUD_API_OFF"* ]]; then
          echo "ERROR: (gcloud) SERVICE_DISABLED: API has not been used in project 123456789012 before or it is disabled" >&2; exit 1; fi
        filter="$(opt --filter "$@")"; where="$(opt --region "$@")"; [ -n "$where" ] || where="$(opt --location "$@")"
        network="$(opt --network "$@")"
        for f in "$dir"/*; do
          [ -f "$f" ] || continue
          if [ -n "$filter" ]; then
            hit=0
            while IFS= read -r part; do grep -qxF "match=$part" "$f" && hit=1; done <<<"${filter// OR /$'\n'}"
            [ "$hit" = 1 ] || continue
          fi
          [ -z "$network" ] || [ "$(val network "$f")" = "$network" ] || continue
          loc="$(val loc "$f")"
          [ -z "$where" ] || [ -z "$loc" ] || [ "$loc" = "$where" ] || continue
          case " $* " in *" --global "*) [ -z "$loc" ] || continue ;; esac
          printf '%s\t%s\n' "$(basename "$f")" "$loc"
        done ;;
      describe)
        f="$dir/$name"; [ -f "$f" ] || { echo "ERROR: (gcloud) NOT_FOUND: $name was not found" >&2; exit 1; }
        fmt="$(opt --format "$@")"
        case "$fmt" in json) val json "$f" ;; value\(*) key="${fmt#value(}"; val "${key%)}" "$f" ;; esac ;;
      patch)
        f="$dir/$name"; [ -f "$f" ] || exit 1
        case "$*" in *--no-deletion-protection*) sed -i '/^protected=1$/d' "$f" ;; esac ;;
      delete)
        f="$dir/$name"; [ -f "$f" ] || { echo "ERROR: (gcloud) NOT_FOUND: The resource $name was not found" >&2; exit 1; }
        grep -qx 'protected=1' "$f" && { echo "ERROR: (gcloud) The instance or operation is not in an appropriate state: deletion protection is enabled" >&2; exit 1; }
        blocker="$(val blocked_by "$f")"
        if [ -n "$blocker" ] && [ -f "$S/res/$blocker" ]; then
          echo "ERROR: (gcloud) resourceInUseByAnotherResource: $name is already being used by $blocker" >&2; exit 1
        fi
        n="$(val fail_delete "$f")"
        if [ -n "$n" ] && [ "$n" -gt 0 ]; then
          sed -i "s/^fail_delete=.*/fail_delete=$((n - 1))/" "$f"
          echo "ERROR: (gcloud) resourceInUseByAnotherResource: $name is already being used" >&2; exit 1
        fi
        rm "$f"; echo "delete $type $name" >> "$S/deletes.log" ;;
    esac ;;
esac
