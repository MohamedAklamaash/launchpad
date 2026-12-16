#!/bin/bash
set -uo pipefail

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: delete_gcp_launchpad.sh [--dry-run | --verify [--json]] [--keep-access] [--all]

Removes everything Launchpad created in YOUR Google Cloud project for one infrastructure, down
to the last billable resource, then Launchpad's access. Run it in Cloud Shell as a project Owner.

Use the dashboard's "Delete everything" first while Launchpad can still clean up; this script
removes what is left (or everything, if Launchpad can no longer reach the project). It finds
resources by the labels Launchpad puts on them (launchpad-infra=<infrastructure id>) and, for
resources Google Cloud cannot label (network, subnet, router, firewall, address), by the
infrastructure's name prefix lp-<hash>. It never deletes anything without one of the two.

What it deletes, in order (each step skips what is already gone; re-running is safe):
  1. Cloud Run services, GKE clusters, Compute Engine VMs
  2. Cloud SQL instances (deletion protection is switched off first; no final backup is kept),
     Memorystore instances
  3. Artifact Registry repositories (with every image), Secret Manager secrets
  4. Load balancers a GKE Ingress left behind (forwarding rules and the proxies, URL maps,
     backend services and health checks behind them), network endpoint groups and firewall
     rules on the infrastructure's network
  5. Router and Cloud NAT, reserved addresses, the service-networking peering, subnet, network
  6. This infrastructure's Terraform state (gs://lp-tfstate-<hash>/infra/<id>/)
  7. Access: this infrastructure's workload identity provider and its impersonation binding.
     When no other Launchpad infrastructure uses the project (or with --all): the pool
     "launchpad", the service accounts launchpad-deployer, launchpad-runtime and
     launchpad-builder with their project role bindings, the custom role launchpadGceDeployer,
     and the state and build buckets (only buckets that belong to this project).
Then it runs --verify and exits with its code.

Launchpad writes no Cloud DNS records and creates no KMS keys in GCP today. Enabled APIs are
left on (they cost nothing). Deleted pools, providers and service accounts stay recoverable for
about 30 days; Cloud SQL instance names stay reserved for about a week.

Options:
  --dry-run       List exactly what would be deleted. Changes nothing.
  --verify        Read-only leftover report with a cost-per-day estimate. Exit 0: nothing
                  billable left. 2: something billable is left. 3: something could not be
                  checked, so "nothing left" cannot be claimed.
  --json          With --verify: print one JSON object only (Launchpad can store it).
  --keep-access   Delete the resources but keep Launchpad's access and the buckets.
  --all           Also remove the shared access objects and buckets even if other Launchpad
                  infrastructures still use this project.

Environment variables (the dashboard's command sets these for you):
  LAUNCHPAD_INFRA_ID              Infrastructure id (required).
  LAUNCHPAD_GCP_PROJECT_ID        Project the infrastructure was created for.
  LAUNCHPAD_REGION                Region of the infrastructure (default us-central1).
  LAUNCHPAD_ASSUME_YES=1          Skip the typed project-id confirmation.
  LAUNCHPAD_RETRY_SLEEP           Seconds between retry passes (default 30).
USAGE
  exit 0
fi

# Everything lives in main, called on the last line, so a truncated download runs nothing.
main() {

MODE=delete
JSON=0
KEEP_ACCESS=0
ALL=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) MODE=dry-run ;;
    --verify) MODE=verify ;;
    --json) JSON=1 ;;
    --keep-access) KEEP_ACCESS=1 ;;
    --all) ALL=1 ;;
    *) _fail "Unknown option: $arg (try --help)" ;;
  esac
done
[ "$JSON" = 0 ] || [ "$MODE" = verify ] || _fail "--json only goes with --verify."

INFRA_ID="${LAUNCHPAD_INFRA_ID:-}"
[[ "$INFRA_ID" =~ ^[0-9a-fA-F-]{36}$ ]] \
  || _fail "LAUNCHPAD_INFRA_ID must be the infrastructure id (a UUID). Copy the command from the dashboard again."
REGION="${LAUNCHPAD_REGION:-us-central1}"
[[ "$REGION" =~ ^[a-z]+-[a-z]+[0-9]+$ ]] || _fail "LAUNCHPAD_REGION '$REGION' is not a Google Cloud region."
RETRY_SLEEP="${LAUNCHPAD_RETRY_SLEEP:-30}"
command -v gcloud >/dev/null 2>&1 \
  || _fail "gcloud is not installed. Open Cloud Shell (https://shell.cloud.google.com) and run the command there."
[ -n "$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -1)" ] \
  || _fail "gcloud is not signed in. Run: gcloud auth login"
PROJECT_ID="${LAUNCHPAD_GCP_PROJECT_ID:-${LAUNCHPAD_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}}"
[ -n "$PROJECT_ID" ] || _fail "No project. Set LAUNCHPAD_GCP_PROJECT_ID (the dashboard's command does)."
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)' 2>/dev/null || true)"
[ -n "$PROJECT_NUMBER" ] || _fail "Cannot read project '$PROJECT_ID'. Check the id and that you can see it: gcloud projects list"

# Names derived exactly as create_gcp_service_account.sh and the Terraform layout derive them.
NAME="lp-$(_sha256 "$INFRA_ID" | cut -c1-12)"
NETWORK="${NAME}-vpc"
PROVIDER_ID="lp-$(_sha256 "$INFRA_ID" | cut -c1-24)"
WIF_POOL_ID="launchpad"
STATE_BUCKET="lp-tfstate-$(_sha256 "$PROJECT_ID" | cut -c1-20)"
BUILD_BUCKET="lp-build-$(_sha256 "$PROJECT_ID" | cut -c1-20)"
SA_IDS="launchpad-deployer launchpad-runtime launchpad-builder"
CUSTOM_ROLES="launchpadGceDeployer"
PRINCIPAL="principal://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${WIF_POOL_ID}/subject/infra:${INFRA_ID}"
LABEL="launchpad-infra=${INFRA_ID}"

INVENTORY=""
CHECKED=""
UNCHECKED=""

if [ "$MODE" = verify ]; then
  _report
  exit "$REPORT_EXIT"
fi

_inventory
echo "Launchpad: remove infrastructure $INFRA_ID from Google Cloud project $PROJECT_ID ($REGION)"
echo "  Name prefix: $NAME    Label: $LABEL"
[ "$MODE" = dry-run ] && echo "  Mode: DRY RUN (no changes)"
echo ""
_print_plan
if [ -n "$UNCHECKED" ]; then
  echo ""
  echo "Could not list:${UNCHECKED}. Those are not in the plan; the check at the end reports them."
fi
[ "$MODE" = dry-run ] && exit 0
if [ -z "$INVENTORY" ]; then
  echo "Nothing to delete."
else
  _confirm
  _delete_all
fi
echo ""
_report
exit "$REPORT_EXIT"
}

_fail() {
  echo "" >&2
  echo "ERROR: $*" >&2
  exit 1
}

_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s' "$1" | sha256sum | cut -d' ' -f1
  else
    printf '%s' "$1" | shasum -a 256 | cut -d' ' -f1
  fi
}

# BEGIN GENERATED COSTS (gcp/teardown_costs.json)
_cost_of() {
  case "$1" in
    container.cluster) echo 2.40 ;;
    redis.instance) echo 1.18 ;;
    compute.forwardingRule) echo 0.60 ;;
    compute.instance) echo 0.40 ;;
    sql.instance) echo 0.25 ;;
    compute.address) echo 0.24 ;;
    compute.globalAddress) echo 0.24 ;;
    artifactregistry.repository) echo 0.01 ;;
    storage.bucket) echo 0.01 ;;
    storage.objects) echo 0.01 ;;
    secretmanager.secret) echo 0.002 ;;
    *) echo 0 ;;
  esac
}
_billable() {
  case "$1" in
    artifactregistry.repository) return 0 ;;
    compute.address) return 0 ;;
    compute.forwardingRule) return 0 ;;
    compute.globalAddress) return 0 ;;
    compute.instance) return 0 ;;
    container.cluster) return 0 ;;
    redis.instance) return 0 ;;
    secretmanager.secret) return 0 ;;
    sql.instance) return 0 ;;
    storage.bucket) return 0 ;;
    storage.objects) return 0 ;;
    *) return 1 ;;
  esac
}
# END GENERATED COSTS

# One leftover per line: kind <TAB> name <TAB> location <TAB> owner.
_add() {
  INVENTORY="${INVENTORY}$1	$2	$3	$4
"
}

# Runs one read into LIST_OUT; on failure records the scope as unchecked, unless the API is off
# (then nothing of that kind can exist).
_list() {
  local scope="$1" out
  shift
  LIST_OUT=""
  if out="$("$@" 2>&1)"; then
    CHECKED="$CHECKED $scope"
    LIST_OUT="$out"
    return 0
  fi
  case "$out" in
    *SERVICE_DISABLED*|*accessNotConfigured*|*"has not been used in project"*|*"not enabled on project"*) CHECKED="$CHECKED $scope" ;;
    *) UNCHECKED="$UNCHECKED $scope" ;;
  esac
  return 1
}

# kind, scope, owner, location to use when the listing prints none, then the list command.
_collect() {
  local kind="$1" scope="$2" owner="$3" where="$4" name loc
  shift 4
  _list "$scope" "$@" || return 0
  while IFS=$'\t' read -r name loc; do
    [ -n "$name" ] && _add "$kind" "$name" "${loc:-$where}" "$owner"
  done <<<"$LIST_OUT"
}

_inventory() {
  local p=(--project "$PROJECT_ID")
  _collect run.service run sweep "$REGION" gcloud run services list "${p[@]}" --region "$REGION" \
    --filter="metadata.labels.$LABEL" --format='value(metadata.name)'
  _collect container.cluster gke terraform "$REGION" gcloud container clusters list "${p[@]}" \
    --filter="resourceLabels.$LABEL" --format='value(name,location)'
  _collect compute.instance compute.instances terraform "$REGION" gcloud compute instances list "${p[@]}" \
    --filter="labels.$LABEL" --format='value(name,zone.basename())'
  _collect sql.instance sql terraform "$REGION" gcloud sql instances list "${p[@]}" \
    --filter="settings.userLabels.$LABEL" --format='value(name,region)'
  _collect redis.instance redis terraform "$REGION" gcloud redis instances list "${p[@]}" --region "$REGION" \
    --filter="labels.$LABEL" --format='value(name.basename())'
  _collect artifactregistry.repository artifacts terraform "$REGION" gcloud artifacts repositories list "${p[@]}" \
    --location "$REGION" --filter="labels.$LABEL" --format='value(name.basename())'
  _collect secretmanager.secret secrets terraform global gcloud secrets list "${p[@]}" \
    --filter="labels.$LABEL" --format='value(name.basename())'
  _ingress_chain
  _collect compute.networkEndpointGroup compute.negs sweep global gcloud compute network-endpoint-groups list "${p[@]}" \
    --filter="network~/networks/${NETWORK}\$" --format='value(name,zone.basename())'
  _collect compute.firewall compute.firewalls sweep global gcloud compute firewall-rules list "${p[@]}" \
    --filter="network~/networks/${NETWORK}\$" --format='value(name)'
  local network_found=0
  if _list compute.networks gcloud compute networks list "${p[@]}" --filter="name=${NETWORK}" --format='value(name)' \
      && [ -n "$LIST_OUT" ]; then
    network_found=1
    _collect compute.peering compute.peerings terraform global gcloud compute networks peerings list "${p[@]}" \
      --network "$NETWORK" --flatten=peerings --format='value(peerings.name)'
  fi
  _collect compute.router compute.routers terraform "$REGION" gcloud compute routers list "${p[@]}" \
    --filter="name~^${NAME}-" --format='value(name,region.basename())'
  _collect compute.address compute.addresses terraform "$REGION" gcloud compute addresses list "${p[@]}" \
    --filter="name~^${NAME}- AND region:*" --format='value(name,region.basename())'
  _collect compute.globalAddress compute.addresses.global terraform global gcloud compute addresses list "${p[@]}" \
    --global --filter="name~^${NAME}-" --format='value(name)'
  _collect compute.subnetwork compute.subnets terraform "$REGION" gcloud compute networks subnets list "${p[@]}" \
    --filter="name~^${NAME}-" --format='value(name,region.basename())'
  [ "$network_found" = 0 ] || _add compute.network "$NETWORK" global terraform
  _state_objects
  [ "$KEEP_ACCESS" = 1 ] || _access_inventory
}

# Forwarding rules on this network or on its reserved ingress address, and the chain behind each
# (target proxy, URL map, backend services, health checks): what a GKE Ingress leaves behind when
# the cluster goes before the Ingress.
_ingress_chain() {
  local p=(--project "$PROJECT_ID") ip rules name loc target
  ip="$(gcloud compute addresses describe "${NAME}-ingress" --global "${p[@]}" --format='value(address)' 2>/dev/null || true)"
  local filter="network~/networks/${NETWORK}\$"
  [ -z "$ip" ] || filter="$filter OR IPAddress=$ip"
  _list compute.forwardingRules gcloud compute forwarding-rules list "${p[@]}" \
    --filter="$filter" --format='value(name,region.basename())' || return 0
  rules="$LIST_OUT"
  while IFS=$'\t' read -r name loc; do
    [ -n "$name" ] || continue
    _add compute.forwardingRule "$name" "${loc:-global}" sweep
    target="$(gcloud compute forwarding-rules describe "$name" "${p[@]}" "$(_where "${loc:-global}")" \
      --format='value(target)' 2>/dev/null || true)"
    _chain_from "$target"
  done <<<"$rules"
}

_chain_from() {
  local url="$1" p=(--project "$PROJECT_ID") kind name json service
  [ -n "$url" ] || return 0
  name="${url##*/}"
  case "$url" in
    */targetHttpProxies/*) kind=compute.targetHttpProxy ;;
    */targetHttpsProxies/*) kind=compute.targetHttpsProxy ;;
    */urlMaps/*) kind=compute.urlMap ;;
    */backendServices/*) kind=compute.backendService ;;
    */healthChecks/*) kind=compute.healthCheck ;;
    *) return 0 ;;
  esac
  case "$INVENTORY" in *"$kind	$name	"*) return 0 ;; esac
  _add "$kind" "$name" global sweep
  json="$(gcloud compute "$(_noun "$kind")" describe "$name" "${p[@]}" --global --format=json 2>/dev/null || true)"
  for service in $(printf '%s' "$json" | grep -oE '"https://[^"]*/(urlMaps|backendServices|healthChecks)/[a-z0-9-]+"' | tr -d '"' | sort -u); do
    _chain_from "$service"
  done
}

_noun() {
  case "$1" in
    compute.forwardingRule) echo forwarding-rules ;;
    compute.targetHttpProxy) echo target-http-proxies ;;
    compute.targetHttpsProxy) echo target-https-proxies ;;
    compute.urlMap) echo url-maps ;;
    compute.backendService) echo backend-services ;;
    compute.healthCheck) echo health-checks ;;
    compute.networkEndpointGroup) echo network-endpoint-groups ;;
    compute.firewall) echo firewall-rules ;;
    compute.router) echo routers ;;
    compute.address|compute.globalAddress) echo addresses ;;
    compute.subnetwork) echo "networks subnets" ;;
    compute.network) echo networks ;;
    compute.instance) echo instances ;;
  esac
}

_where() {
  case "$1" in
    global) echo --global ;;
    *-[a-z]) echo "--zone=$1" ;;
    *) echo "--region=$1" ;;
  esac
}

_state_objects() {
  local out
  if out="$(gcloud storage ls "gs://${STATE_BUCKET}/infra/${INFRA_ID}/" 2>&1)"; then
    CHECKED="$CHECKED storage.state"
    [ -z "$out" ] || _add storage.objects "gs://${STATE_BUCKET}/infra/${INFRA_ID}/" "$REGION" terraform
  else
    case "$out" in
      *"404"*|*"not found"*|*"matched no objects"*) CHECKED="$CHECKED storage.state" ;;
      *) UNCHECKED="$UNCHECKED storage.state" ;;
    esac
  fi
}

_access_inventory() {
  local p=(--project "$PROJECT_ID") state listing id others=""
  state="$(gcloud iam workload-identity-pools providers describe "$PROVIDER_ID" "${p[@]}" --location global \
    --workload-identity-pool "$WIF_POOL_ID" --format='value(state)' 2>/dev/null || echo MISSING)"
  [ "$state" != ACTIVE ] || _add iam.workloadIdentityPoolProvider "$PROVIDER_ID" global access
  if grep -qxF "$PRINCIPAL" < <(gcloud iam service-accounts get-iam-policy \
      "launchpad-deployer@${PROJECT_ID}.iam.gserviceaccount.com" "${p[@]}" \
      --flatten='bindings[].members' --format='value(bindings.members)' 2>/dev/null); then
    _add iam.impersonationBinding "$PRINCIPAL" global access
  fi
  CHECKED="$CHECKED iam.provider"
  SHARED=1
  if [ "$ALL" != 1 ]; then
    if listing="$(gcloud iam workload-identity-pools providers list "${p[@]}" --location global \
        --workload-identity-pool "$WIF_POOL_ID" --format='value(name.basename())' 2>&1)"; then
      for id in $listing; do [ "$id" = "$PROVIDER_ID" ] || others="$others $id"; done
    else
      case "$listing" in
        *NOT_FOUND*|*"not found"*) ;;
        *) others=" (unknown: could not list the pool)" ;;
      esac
    fi
    if [ -n "$others" ]; then
      SHARED=0
      OTHERS="$others"
      return 0
    fi
  fi
  state="$(gcloud iam workload-identity-pools describe "$WIF_POOL_ID" "${p[@]}" --location global \
    --format='value(state)' 2>/dev/null || echo MISSING)"
  [ "$state" != ACTIVE ] || _add iam.workloadIdentityPool "$WIF_POOL_ID" global access
  for id in $SA_IDS; do
    if gcloud iam service-accounts describe "${id}@${PROJECT_ID}.iam.gserviceaccount.com" "${p[@]}" >/dev/null 2>&1; then
      _add iam.serviceAccount "${id}@${PROJECT_ID}.iam.gserviceaccount.com" global access
    fi
  done
  for id in $CUSTOM_ROLES; do
    if gcloud iam roles describe "$id" "${p[@]}" >/dev/null 2>&1; then
      _add iam.customRole "$id" global access
    fi
  done
  for id in "$STATE_BUCKET" "$BUILD_BUCKET"; do
    if gcloud storage buckets describe "gs://$id" --format='value(name)' >/dev/null 2>&1; then
      if [ "$(gcloud storage buckets describe "gs://$id" --raw --format='value(projectNumber)' 2>/dev/null || true)" = "$PROJECT_NUMBER" ]; then
        _add storage.bucket "gs://$id" "$REGION" access
      fi
    fi
  done
}

_print_plan() {
  local kind name loc owner n=0
  [ -n "$INVENTORY" ] || { echo "Nothing Launchpad created was found."; _print_kept; return 0; }
  echo "Will delete:"
  while IFS=$'\t' read -r kind name loc owner; do
    [ -n "$kind" ] || continue
    n=$((n + 1))
    printf '  %-34s %s (%s)\n' "$kind" "$name" "$loc"
  done <<<"$INVENTORY"
  echo "  ($n item(s))"
  _print_kept
}

_print_kept() {
  if [ "$KEEP_ACCESS" = 1 ]; then
    echo "Kept (--keep-access): Launchpad's access, the state and build buckets."
  elif [ "${SHARED:-1}" = 0 ]; then
    echo "Kept: the pool, service accounts, custom role and buckets; other Launchpad infrastructures use"
    echo "this project (providers:${OTHERS:-}). Run with --all to remove them anyway."
  fi
}

_confirm() {
  [ "${LAUNCHPAD_ASSUME_YES:-0}" = 1 ] && return 0
  local typed
  echo ""
  printf 'Type the project id (%s) to delete all of the above: ' "$PROJECT_ID"
  read -r typed || true
  [ "$typed" = "$PROJECT_ID" ] || _fail "Confirmation did not match. Nothing was deleted."
}

# Deletion order: the inventory is already in dependency order. Passes repeat the failures, since
# a subnet or address can stay "in use" for minutes after what used it is gone.
_delete_all() {
  local pending="$INVENTORY" failed pass=1 kind name loc owner out
  while [ -n "$pending" ] && [ "$pass" -le 5 ]; do
    failed=""
    while IFS=$'\t' read -r kind name loc owner; do
      [ -n "$kind" ] || continue
      if out="$(_delete "$kind" "$name" "$loc" 2>&1)"; then
        echo "Deleted: $kind $name"
        continue
      fi
      case "$out" in
        *NOT_FOUND*|*"not found"*|*"404"*) echo "Already gone: $kind $name"; continue ;;
        *PERMISSION_DENIED*|*"403"*|*"does not have"*)
          echo "" >&2
          echo "ERROR: Google Cloud refused deleting $kind $name:" >&2
          printf '%s\n' "$out" | sed 's/^/  /' >&2
          echo "Run this as a project Owner (or with the role that manages $kind), then re-run: finished steps are skipped." >&2
          exit 1 ;;
      esac
      failed="${failed}${kind}	${name}	${loc}	${owner}
"
      LAST_ERROR="$out"
    done <<<"$pending"
    pending="$failed"
    if [ -n "$pending" ]; then
      echo "  $(printf '%s' "$pending" | grep -c .) still in use; retrying (pass $((pass + 1)) of 5)..."
      sleep $((RETRY_SLEEP * pass))
    fi
    pass=$((pass + 1))
  done
  if [ -n "$pending" ]; then
    echo ""
    echo "Could not delete after 5 passes (last error below). The report that follows lists them with commands:"
    printf '%s\n' "${LAST_ERROR:-}" | sed 's/^/  /'
  fi
}

_delete_command() {
  local kind="$1" name="$2" loc="$3" proj="--project $PROJECT_ID"
  case "$kind" in
    run.service) echo "gcloud run services delete $name --region $loc $proj --quiet" ;;
    container.cluster) echo "gcloud container clusters delete $name --location $loc $proj --quiet" ;;
    sql.instance) echo "gcloud sql instances patch $name --no-deletion-protection $proj --quiet && gcloud sql instances delete $name $proj --quiet" ;;
    redis.instance) echo "gcloud redis instances delete $name --region $loc $proj --quiet" ;;
    artifactregistry.repository) echo "gcloud artifacts repositories delete $name --location $loc $proj --quiet" ;;
    secretmanager.secret) echo "gcloud secrets delete $name $proj --quiet" ;;
    compute.peering) echo "gcloud compute networks peerings delete $name --network $NETWORK $proj --quiet" ;;
    compute.firewall|compute.network|compute.targetHttpProxy|compute.targetHttpsProxy|compute.urlMap|compute.backendService|compute.healthCheck)
      if [ "$kind" = compute.firewall ] || [ "$kind" = compute.network ]; then
        echo "gcloud compute $(_noun "$kind") delete $name $proj --quiet"
      else
        echo "gcloud compute $(_noun "$kind") delete $name --global $proj --quiet"
      fi ;;
    compute.*) echo "gcloud compute $(_noun "$kind") delete $name $(_where "$loc") $proj --quiet" ;;
    storage.objects) echo "gcloud storage rm --recursive $name" ;;
    storage.bucket) echo "gcloud storage rm --recursive $name" ;;
    iam.workloadIdentityPoolProvider) echo "gcloud iam workload-identity-pools providers delete $name --workload-identity-pool $WIF_POOL_ID --location global $proj --quiet" ;;
    iam.impersonationBinding) echo "gcloud iam service-accounts remove-iam-policy-binding launchpad-deployer@${PROJECT_ID}.iam.gserviceaccount.com --member $name --role roles/iam.workloadIdentityUser $proj --quiet" ;;
    iam.workloadIdentityPool) echo "gcloud iam workload-identity-pools delete $name --location global $proj --quiet" ;;
    iam.serviceAccount) echo "gcloud iam service-accounts delete $name $proj --quiet" ;;
    iam.customRole) echo "gcloud iam roles delete $name $proj --quiet" ;;
  esac
}

_delete() {
  local kind="$1" name="$2" loc="$3" p=(--project "$PROJECT_ID") role
  case "$kind" in
    run.service) gcloud run services delete "$name" --region "$loc" "${p[@]}" --quiet ;;
    container.cluster) gcloud container clusters delete "$name" --location "$loc" "${p[@]}" --quiet ;;
    sql.instance)
      gcloud sql instances patch "$name" --no-deletion-protection "${p[@]}" --quiet >/dev/null 2>&1 || true
      gcloud sql instances delete "$name" "${p[@]}" --quiet ;;
    redis.instance) gcloud redis instances delete "$name" --region "$loc" "${p[@]}" --quiet ;;
    artifactregistry.repository) gcloud artifacts repositories delete "$name" --location "$loc" "${p[@]}" --quiet ;;
    secretmanager.secret) gcloud secrets delete "$name" "${p[@]}" --quiet ;;
    compute.peering) gcloud compute networks peerings delete "$name" --network "$NETWORK" "${p[@]}" --quiet ;;
    compute.subnetwork) gcloud compute networks subnets delete "$name" --region "$loc" "${p[@]}" --quiet ;;
    compute.firewall|compute.network) gcloud compute "$(_noun "$kind")" delete "$name" "${p[@]}" --quiet ;;
    compute.targetHttpProxy|compute.targetHttpsProxy|compute.urlMap|compute.backendService|compute.healthCheck)
      gcloud compute "$(_noun "$kind")" delete "$name" --global "${p[@]}" --quiet ;;
    compute.*) gcloud compute "$(_noun "$kind")" delete "$name" "$(_where "$loc")" "${p[@]}" --quiet ;;
    storage.objects|storage.bucket) gcloud storage rm --recursive "$name" ;;
    iam.workloadIdentityPoolProvider)
      gcloud iam workload-identity-pools providers delete "$name" --workload-identity-pool "$WIF_POOL_ID" \
        --location global "${p[@]}" --quiet ;;
    iam.impersonationBinding)
      gcloud iam service-accounts remove-iam-policy-binding "launchpad-deployer@${PROJECT_ID}.iam.gserviceaccount.com" \
        --member "$name" --role roles/iam.workloadIdentityUser "${p[@]}" --quiet ;;
    iam.workloadIdentityPool) gcloud iam workload-identity-pools delete "$name" --location global "${p[@]}" --quiet ;;
    iam.serviceAccount)
      for role in $(gcloud projects get-iam-policy "$PROJECT_ID" --flatten='bindings[].members' \
          --filter="bindings.members:serviceAccount:$name" --format='value(bindings.role)' 2>/dev/null | cut -f1 | sort -u); do
        gcloud projects remove-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$name" --role "$role" \
          --all --quiet >/dev/null || return 1
      done
      gcloud iam service-accounts delete "$name" "${p[@]}" --quiet ;;
    iam.customRole) gcloud iam roles delete "$name" "${p[@]}" --quiet ;;
    *) echo "no delete for $kind" >&2; return 1 ;;
  esac
}


_report() {
  local kind name loc owner total=0 billable=0 lines="" cost
  INVENTORY=""
  CHECKED=""
  UNCHECKED=""
  _inventory
  while IFS=$'\t' read -r kind name loc owner; do
    [ -n "$kind" ] || continue
    cost="$(_cost_of "$kind")"
    if _billable "$kind"; then
      billable=1
      total="$(awk -v a="$total" -v b="$cost" 'BEGIN { printf "%.3f", a + b }')"
    fi
    lines="${lines}${kind}	${name}	${loc}	${owner}	${cost}	$(_delete_command "$kind" "$name" "$loc")
"
  done <<<"$INVENTORY"
  if [ "$billable" = 1 ]; then REPORT_EXIT=2; elif [ -n "$UNCHECKED" ]; then REPORT_EXIT=3; else REPORT_EXIT=0; fi
  if [ "$JSON" = 1 ]; then
    _report_json "$lines" "$total"
    return 0
  fi
  echo "Leftover check for infrastructure $INFRA_ID in project $PROJECT_ID (read-only)"
  if [ -n "$lines" ]; then
    while IFS=$'\t' read -r kind name loc owner cost cmd; do
      [ -n "$kind" ] || continue
      if _billable "$kind"; then
        printf '  [BILLABLE ~$%s/day] %s %s (%s)\n' "$cost" "$kind" "$name" "$loc"
      else
        printf '  [left] %s %s (%s)\n' "$kind" "$name" "$loc"
      fi
      echo "      delete: $cmd"
    done <<<"$lines"
  fi
  [ -z "$UNCHECKED" ] || echo "  [UNCHECKED] could not list:${UNCHECKED} (run as a project Owner)"
  [ "$KEEP_ACCESS" = 1 ] && echo "  (access objects not checked: --keep-access)"
  [ "${SHARED:-1}" = 0 ] && echo "  (shared access objects not checked: other infrastructures use this project)"
  echo "Costs are list-price estimates, not your bill. A first GKE cluster per billing account is covered by a monthly credit."
  case "$REPORT_EXIT" in
    0) echo "RESULT: nothing billable left"; [ -n "$lines" ] || echo "Nothing left." ;;
    2) echo "RESULT: billable resources remain (~\$${total}/day)" ;;
    3) echo "RESULT: could not check everything" ;;
  esac
}

_report_json() {
  printf '%s' "$1" | python3 -c '
import datetime, json, sys
total, checked, unchecked = float(sys.argv[1]), sys.argv[2].split(), sys.argv[3].split()
leftovers = []
for line in sys.stdin.read().splitlines():
    kind, name, loc, owner, cost, cmd = line.split("\t")
    usd = float(cost)
    leftovers.append({"kind": "gcp:" + kind, "id": name, "name": name, "location": loc, "billable": usd > 0,
                      "usd_per_day": usd, "owner": owner, "status": "present",
                      "reason": "still present", "manual_commands": [cmd]})
ok = not unchecked and not any(l["billable"] for l in leftovers)
print(json.dumps({"ok": ok, "leftovers": leftovers, "usd_per_day_total": round(total, 3),
                  "checked_scopes": sorted(set(checked)), "unchecked_scopes": sorted(set(unchecked)),
                  "checked_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "checker": "customer_script"}))
' "$2" "$CHECKED" "$UNCHECKED"
}

main "$@"
