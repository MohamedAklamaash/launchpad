#!/bin/bash
set -euo pipefail

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: delete_k8s_service_account.sh [--verify | --dry-run | --keep-apps] [options]

Removes Launchpad from one Kubernetes cluster you connected with create_k8s_service_account.sh,
down to the last object, then checks that nothing is left. Run it anywhere `kubectl` reaches the
cluster as a cluster admin.

What it removes (always shown first, then asks you to type the namespace name):
  - the namespace Launchpad deployed into, with everything in it: apps, Services (a LoadBalancer
    Service releases its cloud or MetalLB address first), Ingresses, volume claims, ConfigMaps,
    Secrets, and Launchpad's own ServiceAccount, Role, RoleBinding and token
  - volumes whose reclaim policy is Retain and that were bound to a claim in that namespace: they
    outlive the namespace and keep costing money. Each one is deleted only after you say yes
    (or with --delete-retained-volumes); it is switched to Delete so your storage driver removes
    the disk behind it too
  - the optional cluster-wide read-only ClusterRole and ClusterRoleBinding launchpad-discovery,
    when its binding names this namespace's ServiceAccount
  - other cluster-wide objects labelled launchpad.dev/infra=<LAUNCHPAD_INFRA_ID>

It never touches a namespace that create_k8s_service_account.sh did not create, and it never
force-removes finalizers: if the namespace is stuck terminating, it tells you which objects hold
it and the exact commands to finish, and exits 3.

Modes:
  --verify                   Read-only check: lists anything left, marks what costs money, exits 0
                             when nothing billable is left, 2 when something is, 3 when the check
                             was incomplete. Changes nothing.
  --dry-run                  Show exactly what would be deleted. Changes nothing.
  --keep-apps                Only revoke Launchpad's access (delete its ServiceAccount, which owns
                             its Role, RoleBinding and token, and the cluster-wide read-only
                             launchpad-discovery access if it was granted); your apps keep running.

Options:
  --yes                      Do not ask for the typed confirmation (LAUNCHPAD_ASSUME_YES=1).
  --delete-retained-volumes  Delete Retain volumes without asking (LAUNCHPAD_DELETE_RETAINED_VOLUMES=1).
  --keep-retained-volumes    Keep Retain volumes without asking; they are reported as left over.
  --timeout SECONDS          How long to wait for the namespace and volumes to go (default 300).
  --json FILE                Also write the final check as JSON (the certificate Launchpad stores).
  --report-to URL            Send the final check to Launchpad (the dashboard's certificate shows this
                             command with the URL and a one-time report token). The token is read from
                             LAUNCHPAD_REPORT_TOKEN, never from the command line.
  --mock                     Demo mode: no kubectl calls; reports a clean simulated cluster.

Environment variables:
  LAUNCHPAD_NAMESPACE        Namespace Launchpad used. Default: launchpad.
  LAUNCHPAD_INFRA_ID         Infrastructure id from the dashboard. Checked against the namespace's
                             launchpad.dev/infra label, and used to find labelled objects elsewhere.
  LAUNCHPAD_K8S_CONTEXT      kubectl context to use. Default: the current context.
  LAUNCHPAD_REPORT_URL       Same as --report-to.
  LAUNCHPAD_REPORT_TOKEN     The report token from the dashboard (needed with --report-to).

Exit codes: 0 nothing billable left, 2 something billable left, 3 incomplete check or a namespace
stuck terminating, 4 the check finished but Launchpad could not be told (--report-to), 1 setup error.

Cost estimates are rough list prices: a cloud load balancer is about $0.60 a day (MetalLB and
other on-premises load balancers cost nothing), and a volume about $0.10 per GB per month.
USAGE
  exit 0
fi

SERVICE_ACCOUNT="launchpad-deployer"
# Optional cluster-wide read-only access (create_k8s_service_account.sh --discovery). Cluster-scoped,
# so the namespaced ServiceAccount cannot own it: it is removed by name, and only when its binding
# names this namespace's ServiceAccount (another connection on the same cluster may share the name).
DISCOVERY_ROLE="launchpad-discovery"
DEFAULT_NAMESPACE="launchpad"
LB_USD_PER_DAY="0.60"
VOLUME_USD_PER_GB_MONTH="0.10"
# Namespaced kinds listed when the namespace still exists, and when looking for labelled strays.
NAMESPACED_KINDS="deployments.apps,statefulsets.apps,daemonsets.apps,cronjobs.batch,jobs.batch,horizontalpodautoscalers.autoscaling,ingresses.networking.k8s.io,networkpolicies.networking.k8s.io,services,persistentvolumeclaims,configmaps,secrets,serviceaccounts,roles.rbac.authorization.k8s.io,rolebindings.rbac.authorization.k8s.io,pods"
CLUSTER_KINDS="persistentvolumes,clusterroles.rbac.authorization.k8s.io,clusterrolebindings.rbac.authorization.k8s.io,customresourcedefinitions.apiextensions.k8s.io,storageclasses.storage.k8s.io,ingressclasses.networking.k8s.io,priorityclasses.scheduling.k8s.io,mutatingwebhookconfigurations.admissionregistration.k8s.io,validatingwebhookconfigurations.admissionregistration.k8s.io"

# The whole script lives in main, called on the last line, so a download cut off mid-stream
# (`curl | bash`) fails to parse and runs nothing.
main() {

MODE="delete"
DRY_RUN=0
ASSUME_YES="${LAUNCHPAD_ASSUME_YES:-0}"
RETAINED="${LAUNCHPAD_DELETE_RETAINED_VOLUMES:-ask}"
[ "$RETAINED" = 1 ] && RETAINED=delete
TIMEOUT="${LAUNCHPAD_NAMESPACE_TIMEOUT:-300}"
JSON_OUT=""
REPORT_URL="${LAUNCHPAD_REPORT_URL:-}"
MOCK_MODE="${LAUNCHPAD_MOCK:-0}"
while [ $# -gt 0 ]; do
  case "$1" in
    --verify) MODE="verify" ;;
    --dry-run) DRY_RUN=1 ;;
    --keep-apps) MODE="revoke" ;;
    --yes) ASSUME_YES=1 ;;
    --delete-retained-volumes) RETAINED=delete ;;
    --keep-retained-volumes) RETAINED=keep ;;
    --timeout) TIMEOUT="${2:-}"; shift ;;
    --timeout=*) TIMEOUT="${1#*=}" ;;
    --json) JSON_OUT="${2:-}"; shift ;;
    --json=*) JSON_OUT="${1#*=}" ;;
    --report-to) REPORT_URL="${2:-}"; shift ;;
    --report-to=*) REPORT_URL="${1#*=}" ;;
    --mock) MOCK_MODE=1 ;;
    *) _fail "Unknown option: $1 (try --help)" ;;
  esac
  shift
done
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] || _fail "--timeout must be a number of seconds (got '$TIMEOUT')."

NAMESPACE="${LAUNCHPAD_NAMESPACE:-$DEFAULT_NAMESPACE}"
[[ "$NAMESPACE" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] \
  || _fail "LAUNCHPAD_NAMESPACE must be a DNS label (got '$NAMESPACE')."
case "$NAMESPACE" in
  kube-*|default) _fail "Refusing to touch namespace '$NAMESPACE': Launchpad never uses it." ;;
esac
INFRA_ID="${LAUNCHPAD_INFRA_ID:-}"
[ -z "$INFRA_ID" ] || [[ "$INFRA_ID" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] \
  || _fail "LAUNCHPAD_INFRA_ID must be the infrastructure id from the dashboard (got '$INFRA_ID')."

WORK_DIR="$(umask 077; mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
if [ -n "$REPORT_URL" ]; then
  _report_url_ok "$REPORT_URL" \
    || _fail "--report-to must be an https:// URL (or http://localhost for testing), got '$REPORT_URL'."
  [ -n "${LAUNCHPAD_REPORT_TOKEN:-}" ] || _fail "--report-to needs LAUNCHPAD_REPORT_TOKEN. Copy the full command from the dashboard again."
  [ -n "$INFRA_ID" ] || _fail "--report-to needs LAUNCHPAD_INFRA_ID. Copy the full command from the dashboard again."
  command -v curl >/dev/null 2>&1 || _fail "curl is required to send the report to Launchpad."
  [ -n "$JSON_OUT" ] || JSON_OUT="$WORK_DIR/report.json"
fi

KUBECTL=(kubectl)
[ -z "${LAUNCHPAD_K8S_CONTEXT:-}" ] || KUBECTL+=(--context "$LAUNCHPAD_K8S_CONTEXT")
_reset_report

if [ "$MOCK_MODE" = "1" ]; then
  echo "Launchpad: remove from Kubernetes cluster (MOCK: demo, no kubectl calls)"
  CHECKED_SCOPES+=("namespace $NAMESPACE (simulated)")
  _print_report
  _write_json
  _post_report
  _finish
fi

command -v kubectl >/dev/null 2>&1 || _fail "kubectl is not installed or not on PATH."
CONTEXT="${LAUNCHPAD_K8S_CONTEXT:-$(kubectl config current-context 2>/dev/null || true)}"
[ -n "$CONTEXT" ] || _fail "kubectl has no current context. Run: kubectl config use-context YOUR_CLUSTER (or set LAUNCHPAD_K8S_CONTEXT)."
"${KUBECTL[@]}" get namespace kube-system -o name >/dev/null 2>&1 \
  || _fail "Cannot reach the cluster of context '$CONTEXT'. Check the context and your credentials."

echo "Launchpad: remove from Kubernetes cluster"
echo "  Context:     $CONTEXT"
echo "  Namespace:   $NAMESPACE"
echo "  Infra id:    ${INFRA_ID:-not set (labelled objects outside the namespace are not checked)}"
case "$MODE" in
  verify) echo "  Mode:        VERIFY (read-only)" ;;
  revoke) echo "  Mode:        REVOKE ACCESS ONLY (apps keep running)" ;;
  *) [ "$DRY_RUN" = 1 ] && echo "  Mode:        DRY RUN (no changes)" ;;
esac
echo ""

if [ "$MODE" = "verify" ]; then
  _verify
  _post_report
  _finish
fi

_check_namespace_is_ours
_plan
if [ "$DRY_RUN" = 1 ]; then
  echo ""
  echo "Dry run finished. Nothing was changed."
  exit 0
fi
[ "$NS_STATE" = "absent" ] && [ "$MODE" = "revoke" ] && { echo "Namespace $NAMESPACE does not exist: Launchpad has no access here."; exit 0; }
_confirm

if [ "$MODE" = "revoke" ]; then
  _revoke_access
  exit 0
fi

[ "$NS_STATE" = "absent" ] || _delete_load_balancers
[ "$NS_STATE" = "absent" ] || _delete_namespace
_delete_retained_volumes
_delete_discovery
_delete_labelled_cluster_objects
echo ""
echo "==> Final check (read-only)"
_verify
_post_report
_finish
}

########################################
# HELPERS
########################################

_fail() {
  echo "" >&2
  echo "ERROR: $*" >&2
  exit 1
}

_finish() {
  [ "${NAMESPACE_STUCK:-0}" = 1 ] && exit 3
  [ "${REPORT_FAILED:-0}" = 1 ] && exit 4
  exit "$VERIFY_EXIT"
}

_report_url_ok() {
  local url="$1" rest authority host
  case "$url" in https://?*) return 0 ;; esac
  rest="${url#http://}"
  [ "$rest" != "$url" ] || return 1
  authority="${rest%%/*}"
  host="${authority%%:*}"
  case "$host" in localhost|127.0.0.1) return 0 ;; esac
  return 1
}

# Sends the final check to Launchpad, which stores it as this infrastructure's certificate. The
# token goes in a header read from a mode-0600 file, never on curl's command line.
_post_report() {
  local code body message
  [ -n "$REPORT_URL" ] || return 0
  [ -s "$JSON_OUT" ] || { REPORT_FAILED=1; echo "ERROR: no report to send." >&2; return 0; }
  (umask 077; printf 'X-Launchpad-Report-Token: %s\n' "$LAUNCHPAD_REPORT_TOKEN" > "$WORK_DIR/headers")
  { printf '{"infra_id":%s,"report":' "$(_json_str "$INFRA_ID")"; cat "$JSON_OUT"; printf '}'; } > "$WORK_DIR/body.json"
  echo ""
  echo "Sending the report to Launchpad..."
  code="$(curl -sS -o "$WORK_DIR/response" -w '%{http_code}' --connect-timeout 5 --max-time 30 -X POST "$REPORT_URL" \
    -H 'Content-Type: application/json' -H @"$WORK_DIR/headers" -d @"$WORK_DIR/body.json" || true)"
  code="${code:-000}"
  if [ "$code" = 200 ]; then
    echo "Launchpad stored the report: the dashboard's certificate now shows this check."
    return 0
  fi
  REPORT_FAILED=1
  body="$(cat "$WORK_DIR/response" 2>/dev/null || true)"
  message="$(printf '%s' "$body" | sed -n 's/.*"error"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
  echo "ERROR: Launchpad did not accept the report (HTTP $code). ${message:-}" >&2
  case "$code" in
    000) echo "       Could not reach $REPORT_URL. The check above still stands; run the same command again to send it." >&2 ;;
    401) echo "       The report token is wrong or expired. Copy the command from the dashboard's certificate again." >&2 ;;
    404) echo "       Launchpad does not know this infrastructure's teardown. Check LAUNCHPAD_INFRA_ID." >&2 ;;
  esac
}

_step() {
  echo "==> $*"
}

_k() {
  "${KUBECTL[@]}" "$@"
}

_sleep() {
  sleep "${LAUNCHPAD_RETRY_SLEEP:-2}"
}

# Reads a value; prints "ERR" (and returns 1) when the API call failed for any reason other than
# NotFound, which prints nothing.
_read() {
  local out err
  err="$(mktemp)"
  if out="$(_k "$@" 2>"$err")"; then
    rm -f "$err"
    printf '%s' "$out"
    return 0
  fi
  if grep -q "NotFound\|not found" "$err"; then
    rm -f "$err"
    return 0
  fi
  rm -f "$err"
  printf 'ERR'
  return 1
}

_selector() {
  if [ -n "$INFRA_ID" ]; then
    printf 'launchpad.dev/infra=%s' "$INFRA_ID"
  else
    printf 'launchpad.dev/managed=true'
  fi
}

_gb() {
  # Kubernetes quantity -> GB (decimal), e.g. 10Gi -> 10.74, 500Mi -> 0.52.
  awk -v q="$1" 'BEGIN {
    n = q + 0; u = q; sub(/^[0-9.]+/, "", u)
    m["Ki"]=1024; m["Mi"]=1024^2; m["Gi"]=1024^3; m["Ti"]=1024^4
    m["k"]=1e3; m["K"]=1e3; m["M"]=1e6; m["G"]=1e9; m["T"]=1e12; m[""]=1
    printf "%.2f", n * (u in m ? m[u] : 1) / 1e9
  }'
}

_volume_usd() {
  awk -v gb="$(_gb "$1")" -v p="$VOLUME_USD_PER_GB_MONTH" 'BEGIN { printf "%.2f", gb * p / 30 }'
}

_reset_report() {
  L_KIND=(); L_NAME=(); L_LOC=(); L_BILLABLE=(); L_USD=(); L_STATUS=(); L_REASON=(); L_CMD=()
  CHECKED_SCOPES=(); UNCHECKED_SCOPES=()
}

# _left KIND NAME LOCATION BILLABLE(true|false) USD|null STATUS REASON COMMAND
_left() {
  L_KIND+=("$1"); L_NAME+=("$2"); L_LOC+=("$3"); L_BILLABLE+=("$4"); L_USD+=("$5")
  L_STATUS+=("$6"); L_REASON+=("$7"); L_CMD+=("$8")
}

########################################
# PLAN AND CONFIRMATION
########################################

_check_namespace_is_ours() {
  local managed infra phase
  phase="$(_read get namespace "$NAMESPACE" -o jsonpath='{.status.phase}')" \
    || _fail "Could not read namespace $NAMESPACE. Check your permissions; nothing was changed."
  if [ -z "$phase" ]; then
    NS_STATE="absent"
    return 0
  fi
  NS_STATE="$phase"
  managed="$(_k get namespace "$NAMESPACE" -o jsonpath='{.metadata.labels.app\.kubernetes\.io/managed-by}' 2>/dev/null || true)"
  [ "$managed" = launchpad ] \
    || _fail "Namespace $NAMESPACE was not created by create_k8s_service_account.sh (no app.kubernetes.io/managed-by=launchpad label). Refusing to delete it. Nothing was changed."
  infra="$(_k get namespace "$NAMESPACE" -o jsonpath='{.metadata.labels.launchpad\.dev/infra}' 2>/dev/null || true)"
  if [ -n "$INFRA_ID" ] && [ -n "$infra" ] && [ "$infra" != "$INFRA_ID" ]; then
    _fail "Namespace $NAMESPACE belongs to Launchpad infrastructure $infra, not $INFRA_ID. Refusing to delete it. Nothing was changed."
  fi
}

_plan() {
  local objects lbs pvcs line name size bound policy
  echo "This will remove:"
  if [ "$NS_STATE" = "absent" ]; then
    echo "  namespace $NAMESPACE: already gone"
  elif [ "$MODE" = "revoke" ]; then
    echo "  ServiceAccount $NAMESPACE/$SERVICE_ACCOUNT, and the Role, RoleBinding, token and pull"
    echo "  secret it owns. Your apps, volumes and Services in $NAMESPACE are kept."
    if _discovery_here; then echo "  cluster-wide read-only access: ClusterRoleBinding and ClusterRole $DISCOVERY_ROLE"; fi
  else
    echo "  namespace $NAMESPACE ($NS_STATE) and everything in it:"
    objects="$(_k -n "$NAMESPACE" get "$NAMESPACED_KINDS" -o name 2>/dev/null || true)"
    if [ -n "$objects" ]; then
      printf '%s\n' "$objects" | sed 's/^/    /'
    else
      echo "    (no objects)"
    fi
    lbs="$(_load_balancers)"
    [ -z "$lbs" ] || printf '%s\n' "$lbs" | sed 's/^/  LoadBalancer Service (deleted first, releases its address): /'
    pvcs="$(_claims)"
    while read -r line; do
      [ -n "$line" ] || continue
      read -r name size bound <<<"$line"
      echo "  volume claim $name (${size:-?}), bound to volume ${bound:-none}"
    done <<<"$pvcs"
  fi
  if [ "$MODE" != "revoke" ]; then
    while read -r line; do
      [ -n "$line" ] || continue
      read -r name size policy _ <<<"$line"
      if [ "$policy" = "Retain" ]; then
        echo "  volume $name ($size, reclaim policy Retain): outlives the namespace; asked separately"
      else
        echo "  volume $name ($size, reclaim policy $policy): removed by your storage driver with its claim"
      fi
    done <<<"$(_bound_volumes)"
    if _discovery_here; then echo "  cluster-wide read-only access: ClusterRoleBinding and ClusterRole $DISCOVERY_ROLE"; fi
    while read -r line; do
      if [ -n "$line" ]; then echo "  cluster-wide $line (labelled $(_selector))"; fi
    done <<<"$(_labelled_cluster_objects)"
  fi
}

_confirm() {
  local answer=""
  [ "$ASSUME_YES" = 1 ] && return 0
  { exec 3</dev/tty; } 2>/dev/null || _fail "No terminal to confirm on. Re-run with --yes to delete without the typed confirmation."
  echo ""
  printf 'Type the namespace name (%s) to delete it: ' "$NAMESPACE" > /dev/tty
  IFS= read -r answer <&3 || true
  exec 3<&-
  [ "$answer" = "$NAMESPACE" ] || _fail "Confirmation did not match. Nothing was changed."
}

########################################
# QUERIES (read-only)
########################################

_load_balancers() {
  _k -n "$NAMESPACE" get services \
    -o jsonpath='{range .items[?(@.spec.type=="LoadBalancer")]}{.metadata.name}{"\n"}{end}' 2>/dev/null || true
}

_claims() {
  _k -n "$NAMESPACE" get persistentvolumeclaims \
    -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.spec.resources.requests.storage}{" "}{.spec.volumeName}{"\n"}{end}' 2>/dev/null || true
}

# Volumes whose claim is (or was) in the namespace: "name capacity reclaimPolicy phase".
_bound_volumes() {
  _k get persistentvolumes \
    -o jsonpath="{range .items[?(@.spec.claimRef.namespace==\"$NAMESPACE\")]}{.metadata.name}{\" \"}{.spec.capacity.storage}{\" \"}{.spec.persistentVolumeReclaimPolicy}{\" \"}{.status.phase}{\"\\n\"}{end}" 2>/dev/null || true
}

# True when the launchpad-discovery binding grants this namespace's ServiceAccount.
_discovery_here() {
  local subjects
  subjects="$(_k get clusterrolebinding "$DISCOVERY_ROLE" \
    -o jsonpath='{range .subjects[*]}{.namespace}{"/"}{.name}{"\n"}{end}' 2>/dev/null || true)"
  grep -qx "$NAMESPACE/$SERVICE_ACCOUNT" <<<"$subjects"
}

_delete_discovery() {
  _discovery_here || return 0
  _step "Delete cluster-wide read-only access (ClusterRoleBinding and ClusterRole $DISCOVERY_ROLE)"
  _k delete clusterrolebinding,clusterrole "$DISCOVERY_ROLE" --ignore-not-found | sed 's/^/    /'
}

_labelled_cluster_objects() {
  _k get "$CLUSTER_KINDS" -l "$(_selector)" -o name 2>/dev/null || true
}

########################################
# DELETION
########################################

_revoke_access() {
  _step "Delete ServiceAccount $NAMESPACE/$SERVICE_ACCOUNT (owns the Role, RoleBinding, token and pull secret)"
  _k -n "$NAMESPACE" delete serviceaccount "$SERVICE_ACCOUNT" --ignore-not-found --wait=true | sed 's/^/    /'
  # Clusters onboarded with policy v1 have no owner references; delete those objects by name.
  _k -n "$NAMESPACE" delete rolebinding,role "$SERVICE_ACCOUNT" --ignore-not-found | sed 's/^/    /'
  _k -n "$NAMESPACE" delete secret launchpad-deployer-token launchpad-registry --ignore-not-found | sed 's/^/    /'
  _delete_discovery
  echo ""
  echo "Launchpad's access is revoked: its token no longer works. Your apps in $NAMESPACE keep running."
  echo "To remove them too, run this script again without --keep-apps."
}

_delete_load_balancers() {
  local lbs name deadline
  lbs="$(_load_balancers)"
  [ -n "$lbs" ] || return 0
  _step "Delete LoadBalancer Services first, so their addresses are released"
  while read -r name; do
    if [ -n "$name" ]; then _k -n "$NAMESPACE" delete service "$name" --wait=false | sed 's/^/    /'; fi
  done <<<"$lbs"
  deadline=$((SECONDS + TIMEOUT))
  while [ -n "$(_load_balancers)" ] && [ "$SECONDS" -lt "$deadline" ]; do
    _sleep
  done
  if [ -n "$(_load_balancers)" ]; then
    echo "    WARNING: still deleting after ${TIMEOUT}s; the namespace check below reports what holds them."
  else
    echo "    released"
  fi
}

_delete_namespace() {
  local deadline phase
  # Recorded now: once the claims are gone, only the volumes' claimRef points back here.
  BOUND_BEFORE="$(_bound_volumes)"
  _step "Delete namespace $NAMESPACE and everything in it"
  if [ "$NS_STATE" = "Terminating" ]; then
    echo "    already terminating (an earlier run); waiting for it"
  else
    _k delete namespace "$NAMESPACE" --wait=false | sed 's/^/    /'
  fi
  deadline=$((SECONDS + TIMEOUT))
  while :; do
    phase="$(_read get namespace "$NAMESPACE" -o jsonpath='{.status.phase}' || true)"
    [ -z "$phase" ] && { echo "    namespace deleted"; return 0; }
    if [ "$SECONDS" -ge "$deadline" ]; then break; fi
    _sleep
  done
  NAMESPACE_STUCK=1
  _report_stuck_namespace
}

# Never removes finalizers itself: a finalizer means a controller still has cleanup to do (for
# a LoadBalancer Service, releasing the cloud load balancer), and skipping it leaks the resource.
_report_stuck_namespace() {
  local conditions holders
  echo ""
  echo "    Namespace $NAMESPACE is still terminating after ${TIMEOUT}s. Kubernetes says:"
  conditions="$(_k get namespace "$NAMESPACE" -o jsonpath='{range .status.conditions[?(@.status=="True")]}{.type}{": "}{.message}{"\n"}{end}' 2>/dev/null || true)"
  printf '%s\n' "${conditions:-(no conditions reported)}" | sed 's/^/      /'
  holders="$(_finalizer_holders)"
  if [ -n "$holders" ]; then
    echo "    Objects still holding it (kind/name: finalizers):"
    printf '%s\n' "$holders" | sed 's/^/      /'
  fi
  echo ""
  echo "    This script does not force-remove finalizers. Usually the controller named in the finalizer"
  echo "    is down or cannot reach its cloud API; fix that and the namespace finishes by itself. Then run:"
  echo "      bash delete_k8s_service_account.sh --verify"
  echo "    Only if that controller is gone for good, remove the finalizer by hand (its cleanup, for"
  echo "    example releasing a cloud load balancer or disk, is then skipped: delete that resource in"
  echo "    your cloud console too):"
  while read -r line; do
    [ -n "$line" ] || continue
    echo "      kubectl -n $NAMESPACE patch ${line%%:*} --type=merge -p '{\"metadata\":{\"finalizers\":null}}'"
  done <<<"$holders"
}

_finalizer_holders() {
  _k -n "$NAMESPACE" get "$NAMESPACED_KINDS" \
    -o jsonpath='{range .items[?(@.metadata.finalizers)]}{.kind}{"/"}{.metadata.name}{": "}{.metadata.finalizers}{"\n"}{end}' 2>/dev/null \
    | awk -F/ '{ printf "%s/%s\n", tolower($1), substr($0, length($1) + 2) }' || true
}

_delete_retained_volumes() {
  local line name size policy phase answer deadline
  [ "${NAMESPACE_STUCK:-0}" = 1 ] && return 0
  while read -r line; do
    [ -n "$line" ] || continue
    read -r name size policy phase <<<"$line"
    [ "$policy" = "Retain" ] || continue
    [ -n "$(_read get persistentvolume "$name" -o name || true)" ] || continue
    case "$RETAINED" in
      keep) answer=n ;;
      delete) answer=y ;;
      *)
        answer=n
        if [ "$ASSUME_YES" != 1 ] && { exec 3</dev/tty; } 2>/dev/null; then
          printf 'Volume %s (%s, reclaim policy Retain) held data for namespace %s. Delete it and the disk behind it? The data is lost. [y/N] ' \
            "$name" "$size" "$NAMESPACE" > /dev/tty
          IFS= read -r answer <&3 || true
          exec 3<&-
        fi
        ;;
    esac
    case "$answer" in
      y|Y|yes) ;;
      *) echo "    kept volume $name (reclaim policy Retain); the final check lists it"; continue ;;
    esac
    _step "Delete retained volume $name ($size)"
    # Switching the policy to Delete makes the storage driver delete the disk as well; deleting
    # only the PersistentVolume object would leave the disk in your cloud account.
    _k patch persistentvolume "$name" --type=merge -p '{"spec":{"persistentVolumeReclaimPolicy":"Delete"}}' | sed 's/^/    /'
    deadline=$((SECONDS + TIMEOUT))
    while [ -n "$(_read get persistentvolume "$name" -o name || true)" ] && [ "$SECONDS" -lt "$deadline" ]; do
      _sleep
    done
    if [ -n "$(_read get persistentvolume "$name" -o name || true)" ]; then
      echo "    volume $name is still there: no storage driver deleted it (a static volume?); the final check says what to do"
    else
      echo "    volume $name and its disk deleted"
    fi
  done <<<"${BOUND_BEFORE:-$(_bound_volumes)}"
}

_delete_labelled_cluster_objects() {
  local objects
  objects="$(_labelled_cluster_objects)"
  [ -n "$objects" ] || return 0
  _step "Delete cluster-wide objects labelled $(_selector)"
  while read -r object; do
    [ -n "$object" ] || continue
    case "$object" in
      persistentvolume/*) echo "    skipped $object (volumes are handled above)"; continue ;;
    esac
    _k delete "$object" --ignore-not-found | sed 's/^/    /'
  done <<<"$objects"
}

########################################
# VERIFY (read-only)
########################################

_verify() {
  local phase objects line name size policy usd handle
  _reset_report
  if ! phase="$(_read get namespace "$NAMESPACE" -o jsonpath='{.status.phase}')"; then
    UNCHECKED_SCOPES+=("namespace $NAMESPACE (could not read it)")
  elif [ -z "$phase" ]; then
    CHECKED_SCOPES+=("namespace $NAMESPACE")
  else
    CHECKED_SCOPES+=("namespace $NAMESPACE")
    while read -r name; do
      [ -z "$name" ] || _left "Service" "$name" "$NAMESPACE" true "$LB_USD_PER_DAY" present \
        "LoadBalancer Service: holds a load balancer address" \
        "kubectl -n $NAMESPACE delete service $name"
    done <<<"$(_load_balancers)"
    while read -r line; do
      [ -n "$line" ] || continue
      read -r name size _ <<<"$line"
      _left "PersistentVolumeClaim" "$name" "$NAMESPACE" true "$(_volume_usd "${size:-0}")" present \
        "volume claim (${size:-?})" "kubectl -n $NAMESPACE delete pvc $name"
    done <<<"$(_claims)"
    objects="$(_k -n "$NAMESPACE" get "$NAMESPACED_KINDS" -o name 2>/dev/null || true)"
    while read -r line; do
      case "$line" in
        ""|service/*|persistentvolumeclaim/*|configmap/kube-root-ca.crt|serviceaccount/default) continue ;;
      esac
      _left "${line%%/*}" "${line#*/}" "$NAMESPACE" false null present "left in the namespace" \
        "kubectl -n $NAMESPACE delete $line"
    done <<<"$objects"
    if [ "$phase" = "Terminating" ]; then
      _left "Namespace" "$NAMESPACE" "cluster" false null manual \
        "stuck terminating: $(_k get namespace "$NAMESPACE" -o jsonpath='{range .status.conditions[?(@.status=="True")]}{.message}{" "}{end}' 2>/dev/null || true)" \
        "kubectl get namespace $NAMESPACE -o yaml   # see which finalizers hold it, then fix their controller"
    else
      _left "Namespace" "$NAMESPACE" "cluster" false null present "namespace still exists" \
        "bash delete_k8s_service_account.sh"
    fi
  fi

  if ! line="$(_read get persistentvolumes -o name)"; then
    UNCHECKED_SCOPES+=("persistent volumes (could not list them)")
  else
    CHECKED_SCOPES+=("persistent volumes bound to $NAMESPACE")
    while read -r line; do
      [ -n "$line" ] || continue
      read -r name size policy _ <<<"$line"
      usd="$(_volume_usd "${size:-0}")"
      handle="$(_k get persistentvolume "$name" -o jsonpath='{.spec.csi.driver}{" "}{.spec.csi.volumeHandle}' 2>/dev/null || true)"
      _left "PersistentVolume" "$name" "cluster" true "$usd" "$([ "$policy" = Retain ] && echo retained || echo present)" \
        "volume (${size:-?}, reclaim policy ${policy:-?}) from a claim in $NAMESPACE${handle:+; disk: $handle}" \
        "kubectl patch pv $name --type=merge -p '{\"spec\":{\"persistentVolumeReclaimPolicy\":\"Delete\"}}' && kubectl delete pv $name"
    done <<<"$(_bound_volumes)"
  fi

  if ! objects="$(_read get "$CLUSTER_KINDS" -l "$(_selector)" -o name)"; then
    UNCHECKED_SCOPES+=("cluster-wide objects labelled $(_selector)")
  else
    CHECKED_SCOPES+=("cluster-wide objects labelled $(_selector)")
    while read -r line; do
      [ -n "$line" ] || continue
      case "$line" in persistentvolume/*) _already_listed "${line#*/}" && continue ;; esac
      _left "${line%%/*}" "${line#*/}" "cluster" "$([ "${line%%/*}" = persistentvolume ] && echo true || echo false)" null present \
        "labelled $(_selector)" "kubectl delete $line"
    done <<<"$objects"
  fi

  if _discovery_here && ! _listed "clusterrolebinding.rbac.authorization.k8s.io" "$DISCOVERY_ROLE"; then
    _left "clusterrolebinding" "$DISCOVERY_ROLE" "cluster" false null present \
      "cluster-wide read-only access granted to $NAMESPACE/$SERVICE_ACCOUNT" \
      "kubectl delete clusterrolebinding,clusterrole $DISCOVERY_ROLE"
  fi

  if [ -n "$INFRA_ID" ]; then
    if ! objects="$(_read get "$NAMESPACED_KINDS" -A -l "launchpad.dev/infra=$INFRA_ID" \
        -o jsonpath='{range .items[*]}{.metadata.namespace}{" "}{.kind}{"/"}{.metadata.name}{"\n"}{end}')"; then
      UNCHECKED_SCOPES+=("objects labelled launchpad.dev/infra=$INFRA_ID in other namespaces")
    else
      CHECKED_SCOPES+=("objects labelled launchpad.dev/infra=$INFRA_ID in every namespace")
      while read -r line; do
        [ -n "$line" ] || continue
        read -r name line <<<"$line"
        [ "$name" = "$NAMESPACE" ] && continue
        _left "${line%%/*}" "${line#*/}" "$name" false null present "labelled launchpad.dev/infra=$INFRA_ID" \
          "kubectl -n $name delete ${line}"
      done <<<"$objects"
    fi
  else
    UNCHECKED_SCOPES+=("labelled objects in other namespaces (set LAUNCHPAD_INFRA_ID)")
  fi
  _print_report
  _write_json
}

_listed() {
  local i
  for i in "${!L_NAME[@]}"; do
    [ "${L_KIND[$i]}" = "$1" ] && [ "${L_NAME[$i]}" = "$2" ] && return 0
  done
  return 1
}

_already_listed() {
  local i
  for i in "${!L_NAME[@]}"; do
    [ "${L_KIND[$i]}" = "PersistentVolume" ] && [ "${L_NAME[$i]}" = "$1" ] && return 0
  done
  return 1
}

_print_report() {
  local i billable=0 total="0.00" tag
  echo "== Leftover report: namespace $NAMESPACE"
  for i in "${!L_KIND[@]}"; do
    if [ "${L_BILLABLE[$i]}" = true ]; then
      billable=$((billable + 1))
      tag="[COSTS MONEY ~\$${L_USD[$i]}/day]"
      if [ "${L_USD[$i]}" = null ]; then tag="[COSTS MONEY]"; fi
      [ "${L_USD[$i]}" = null ] || total="$(awk -v a="$total" -v b="${L_USD[$i]}" 'BEGIN { printf "%.2f", a + b }')"
    else
      tag="[left over, free]"
    fi
    echo "  $tag ${L_KIND[$i]} ${L_LOC[$i]}/${L_NAME[$i]}: ${L_REASON[$i]}"
    echo "      fix: ${L_CMD[$i]}"
  done
  for i in "${UNCHECKED_SCOPES[@]+"${UNCHECKED_SCOPES[@]}"}"; do
    echo "  [not checked] $i"
  done
  USD_TOTAL="$total"
  echo ""
  if [ "$billable" -gt 0 ]; then
    echo "RESULT: $billable billable leftover(s), about \$$total a day. Run the fix commands above, then --verify again."
    VERIFY_EXIT=2
  elif [ "${#UNCHECKED_SCOPES[@]}" -gt 0 ] && [ "$MOCK_MODE" != 1 ]; then
    echo "RESULT: incomplete. Nothing billable found in what was checked, but not everything could be checked."
    VERIFY_EXIT=3
  elif [ "${#L_KIND[@]}" -gt 0 ]; then
    echo "RESULT: nothing billable left. ${#L_KIND[@]} free leftover(s) listed above."
    VERIFY_EXIT=0
  else
    echo "RESULT: nothing left. Launchpad has no objects, volumes or access in this cluster."
    VERIFY_EXIT=0
  fi
}

_json_str() {
  printf '"%s"' "$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n\t' '  ')"
}

_json_list() {
  local first=1 item
  printf '['
  for item in "$@"; do
    [ "$first" = 1 ] || printf ','
    first=0
    _json_str "$item"
  done
  printf ']'
}

# The same shape as Launchpad's VerifyReport.to_dict, so the dashboard can store it as the
# certificate.
_write_json() {
  local i first=1 ok=false
  [ -n "$JSON_OUT" ] || return 0
  # As VerifyReport.ok: a volume kept on purpose (status retained) is listed with its cost but
  # does not block the certificate; anything else left, or anything unchecked, does.
  ok=true
  [ "${#UNCHECKED_SCOPES[@]}" = 0 ] || ok=false
  for i in "${!L_KIND[@]}"; do
    [ "${L_STATUS[$i]}" = retained ] || ok=false
  done
  {
    printf '{"ok":%s,"checker":"customer_script","provider":"byo","infra_id":%s,"checked_at":%s,' \
      "$ok" "$([ -n "$INFRA_ID" ] && _json_str "$INFRA_ID" || printf 'null')" "$(_json_str "$(date -u +%Y-%m-%dT%H:%M:%SZ)")"
    printf '"usd_per_day_total":%s,"checked_scopes":%s,"unchecked_scopes":%s,"leftovers":[' \
      "${USD_TOTAL:-0.00}" "$(_json_list "${CHECKED_SCOPES[@]+"${CHECKED_SCOPES[@]}"}")" \
      "$(_json_list "${UNCHECKED_SCOPES[@]+"${UNCHECKED_SCOPES[@]}"}")"
    for i in "${!L_KIND[@]}"; do
      [ "$first" = 1 ] || printf ','
      first=0
      printf '{"kind":%s,"id":%s,"name":%s,"location":%s,"billable":%s,"usd_per_day":%s,"owner":"sweep","status":%s,"reason":%s,"manual_commands":[%s]}' \
        "$(_json_str "${L_KIND[$i]}")" "$(_json_str "${L_LOC[$i]}/${L_NAME[$i]}")" "$(_json_str "${L_NAME[$i]}")" \
        "$(_json_str "${L_LOC[$i]}")" "${L_BILLABLE[$i]}" "${L_USD[$i]}" "$(_json_str "${L_STATUS[$i]}")" \
        "$(_json_str "${L_REASON[$i]}")" "$(_json_str "${L_CMD[$i]}")"
    done
    printf ']}\n'
  } > "$JSON_OUT"
  case "$JSON_OUT" in "$WORK_DIR"/*) ;; *) echo "Report written to $JSON_OUT" ;; esac
}

main "$@"
