#!/bin/bash
# Exercises delete_gcp_launchpad.sh against the stubbed `gcloud` (fake_gcloud.sh): the plan lists
# every labelled or prefixed resource and nothing else, deletion runs in dependency order with
# retries, Cloud SQL protection is switched off first, a GKE Ingress load balancer is followed to
# its health checks, shared access stays while another infrastructure uses the project, and the
# read-only verifier's exit codes, costs and JSON match the contract.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SH="$REPO_ROOT/app_scripts/delete_gcp_launchpad.sh"
BASH_BIN="$(command -v bash)"
INFRA_ID="0193a5b2-7c41-7d3e-9f00-112233445566"
OTHER_INFRA="0193a5b2-7c41-7d3e-9f00-998877665544"
PROJECT="demo-proj"
REGION="us-central1"
FAILURES=0

sha() { printf '%s' "$1" | sha256sum | cut -d' ' -f1; }
NAME="lp-$(sha "$INFRA_ID" | cut -c1-12)"
PROVIDER="lp-$(sha "$INFRA_ID" | cut -c1-24)"
OTHER_PROVIDER="lp-$(sha "$OTHER_INFRA" | cut -c1-24)"
STATE_BUCKET="lp-tfstate-$(sha "$PROJECT" | cut -c1-20)"
BUILD_BUCKET="lp-build-$(sha "$PROJECT" | cut -c1-20)"
LABEL="launchpad-infra=$INFRA_ID"
G="https://www.googleapis.com/compute/v1/projects/$PROJECT/global"

pass() { echo "ok - $1"; }
fail() { echo "FAIL - $1"; FAILURES=$((FAILURES + 1)); }
assert_contains() {
  case "$1" in *"$2"*) pass "$3" ;; *) fail "$3 (expected: $2)"; echo "--- actual ---"; echo "$1"; echo "---" ;; esac
}
assert_not_contains() {
  case "$1" in *"$2"*) fail "$3 (did not expect: $2)" ;; *) pass "$3" ;; esac
}
assert_eq() { if [ "$1" = "$2" ]; then pass "$3"; else fail "$3 (expected '$2', got '$1')"; fi; }
before() {
  local log="$1" a="$2" b="$3" ia ib
  ia="$(grep -nF -- "$a" "$log" | head -1 | cut -d: -f1)"; ib="$(grep -nF -- "$b" "$log" | head -1 | cut -d: -f1)"
  if [ -n "$ia" ] && [ -n "$ib" ] && [ "$ia" -lt "$ib" ]; then pass "$a before $b"; else fail "$a before $b ($ia vs $ib)"; fi
}

setup() {
  STATE_DIR="$(mktemp -d)"
  G_STATE="$STATE_DIR/gcloud"
  mkdir -p "$STATE_DIR/bin" "$G_STATE"
  cp "$SCRIPT_DIR/fake_gcloud.sh" "$STATE_DIR/bin/gcloud"
  chmod +x "$STATE_DIR/bin/gcloud"
}
teardown() { rm -rf "$STATE_DIR"; }

# res <type> <name> [key=value ...]
res() {
  local type="$1" name="$2"
  shift 2
  mkdir -p "$G_STATE/res/$type"
  printf '%s\n' "$@" > "$G_STATE/res/$type/$name"
}
gone() { [ ! -f "$G_STATE/res/$1/$2" ]; }

seed_footprint() {
  res run-services app-web "loc=$REGION" "match=metadata.labels.$LABEL"
  res container-clusters "$NAME" "loc=$REGION" "match=resourceLabels.$LABEL"
  res compute-instances "$NAME-vm" "loc=$REGION-b" "match=labels.$LABEL"
  res sql-instances lp-db0001 "loc=$REGION" "match=settings.userLabels.$LABEL" "protected=1"
  res redis-instances lp-cache01 "loc=$REGION" "match=labels.$LABEL"
  res artifacts-repositories "$NAME" "loc=$REGION" "match=labels.$LABEL"
  res secrets lp-db0001-credentials "match=labels.$LABEL"
  res compute-addresses "$NAME-ingress" "match=name~^$NAME-" "address=34.1.2.3"
  res compute-addresses "$NAME-private-services" "match=name~^$NAME-" \
    "blocked_by=compute-networks-peerings/servicenetworking-googleapis-com"
  res compute-addresses "$NAME-host" "loc=$REGION" "match=name~^$NAME- AND region:*"
  res compute-forwarding-rules k8s2-fr-abc "match=IPAddress=34.1.2.3" "target=$G/targetHttpProxies/k8s2-tp-abc"
  res compute-target-http-proxies k8s2-tp-abc "json={\"urlMap\": \"$G/urlMaps/k8s2-um-abc\"}"
  res compute-url-maps k8s2-um-abc "json={\"defaultService\": \"$G/backendServices/k8s2-bs-abc\"}"
  res compute-backend-services k8s2-bs-abc "json={\"healthChecks\": [\"$G/healthChecks/k8s2-hc-abc\"]}"
  res compute-health-checks k8s2-hc-abc "json={}"
  res compute-network-endpoint-groups k8s1-neg-abc "loc=$REGION-b" "match=network~/networks/$NAME-vpc\$"
  res compute-firewall-rules k8s-fw-abc "match=network~/networks/$NAME-vpc\$"
  res compute-routers "$NAME-router" "loc=$REGION" "match=name~^$NAME-"
  res compute-networks-subnets "$NAME-workloads" "loc=$REGION" "match=name~^$NAME-" "fail_delete=1"
  res compute-networks "$NAME-vpc" "match=name=$NAME-vpc" "blocked_by=compute-networks-subnets/$NAME-workloads"
  res compute-networks-peerings servicenetworking-googleapis-com "network=$NAME-vpc"
  mkdir -p "$G_STATE/objects/$STATE_BUCKET/infra/$INFRA_ID" "$G_STATE/buckets"
  echo '{}' > "$G_STATE/objects/$STATE_BUCKET/infra/$INFRA_ID/default.tfstate"
  touch "$G_STATE/buckets/$STATE_BUCKET" "$G_STATE/buckets/$BUILD_BUCKET"
  echo ACTIVE > "$G_STATE/pool"
  mkdir -p "$G_STATE/sa" "$G_STATE/roles" "$G_STATE/providers"
  echo ACTIVE > "$G_STATE/providers/$PROVIDER"
  for sa in launchpad-deployer launchpad-runtime launchpad-builder; do touch "$G_STATE/sa/$sa@$PROJECT.iam.gserviceaccount.com"; done
  printf 'roles/run.admin\nroles/container.admin\n' > "$G_STATE/roles/serviceAccount:launchpad-deployer@$PROJECT.iam.gserviceaccount.com"
  echo "launchpad-deployer@$PROJECT.iam.gserviceaccount.com principal://iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/launchpad/subject/infra:$INFRA_ID roles/iam.workloadIdentityUser" > "$G_STATE/sa-bindings"
  touch "$G_STATE/custom-role-launchpadGceDeployer"
}

seed_strangers() {
  res compute-networks customer-vpc "match=name=customer-vpc"
  res secrets customer-secret "match=labels.team=payments"
  res sql-instances customer-db "loc=$REGION" "match=settings.userLabels.team=payments"
}

run_script() {
  set +e
  env PATH="$STATE_DIR/bin:$PATH" FAKE_GCLOUD_STATE="$G_STATE" LAUNCHPAD_INFRA_ID="$INFRA_ID" \
    LAUNCHPAD_GCP_PROJECT_ID="$PROJECT" LAUNCHPAD_REGION="$REGION" LAUNCHPAD_RETRY_SLEEP=0 \
    "$@" "$BASH_BIN" "$SH" ${SCRIPT_ARGS:-} >"$STATE_DIR/out" 2>&1 <"${STDIN_FILE:-/dev/null}"
  LAST_EXIT=$?
  set -e
  OUT="$(cat "$STATE_DIR/out")"
}

echo "# dry run lists the whole footprint and changes nothing"
setup; seed_footprint; seed_strangers
SCRIPT_ARGS="--dry-run" run_script
assert_eq "$LAST_EXIT" 0 "dry run exits 0"
for item in "run.service" "app-web" "container.cluster" "lp-db0001" "redis.instance" \
    "artifactregistry.repository" "secretmanager.secret" "compute.forwardingRule" "k8s2-fr-abc" \
    "compute.targetHttpProxy" "compute.urlMap" "compute.backendService" "k8s2-hc-abc" \
    "compute.networkEndpointGroup" "compute.firewall" "compute.router" "compute.address" "compute.globalAddress" \
    "compute.peering" "compute.subnetwork" "compute.network" "storage.objects" "iam.workloadIdentityPoolProvider" \
    "iam.impersonationBinding" "iam.workloadIdentityPool" "iam.serviceAccount" "iam.customRole" "gs://$STATE_BUCKET"; do
  assert_contains "$OUT" "$item" "plan lists $item"
done
assert_not_contains "$OUT" "customer-vpc" "plan leaves an unlabelled network alone"
assert_not_contains "$OUT" "customer-secret" "plan leaves another team's secret alone"
assert_not_contains "$OUT" "customer-db" "plan leaves another team's database alone"
[ ! -f "$G_STATE/deletes.log" ] && pass "dry run deleted nothing" || fail "dry run deleted something"
teardown

echo "# a wrong confirmation deletes nothing"
setup; seed_footprint
printf 'not-the-project\n' > "$STATE_DIR/stdin"
STDIN_FILE="$STATE_DIR/stdin" run_script
assert_eq "$LAST_EXIT" 1 "mismatched confirmation exits 1"
assert_contains "$OUT" "Nothing was deleted" "says nothing was deleted"
[ ! -f "$G_STATE/deletes.log" ] && pass "nothing deleted" || fail "deleted despite a wrong confirmation"
teardown

echo "# full removal in dependency order, then a clean report"
setup; seed_footprint; seed_strangers
printf '%s\n' "$PROJECT" > "$STATE_DIR/stdin"
STDIN_FILE="$STATE_DIR/stdin" run_script
assert_eq "$LAST_EXIT" 0 "full removal exits 0"
assert_contains "$OUT" "RESULT: nothing billable left" "ends with nothing billable left"
assert_contains "$OUT" "Nothing left." "prints the nothing-left line"
assert_contains "$OUT" "retrying (pass 2 of 5)" "retries the subnet that was still in use"
D="$G_STATE/deletes.log"
before "$D" "run-services app-web" "container-clusters $NAME"
before "$D" "compute-forwarding-rules k8s2-fr-abc" "compute-target-http-proxies k8s2-tp-abc"
before "$D" "compute-target-http-proxies" "compute-url-maps k8s2-um-abc"
before "$D" "compute-url-maps" "compute-backend-services k8s2-bs-abc"
before "$D" "compute-backend-services" "compute-health-checks k8s2-hc-abc"
before "$D" "compute-networks-peerings servicenetworking-googleapis-com" "compute-addresses $NAME-private-services"
before "$D" "compute-networks-peerings servicenetworking-googleapis-com" "compute-networks-subnets $NAME-workloads"
before "$D" "compute-networks-subnets $NAME-workloads" "compute-networks $NAME-vpc"
before "$G_STATE/calls.log" "sql instances patch lp-db0001 --no-deletion-protection" "sql instances delete lp-db0001"
for r in "sql-instances lp-db0001" "redis-instances lp-cache01" "compute-instances $NAME-vm" "secrets lp-db0001-credentials" \
    "artifacts-repositories $NAME" "compute-addresses $NAME-ingress" "compute-addresses $NAME-host" "compute-routers $NAME-router"; do
  gone "${r% *}" "${r#* }" && pass "deleted $r" || fail "still there: $r"
done
[ -f "$G_STATE/res/compute-networks/customer-vpc" ] && pass "customer network kept" || fail "customer network deleted"
[ -f "$G_STATE/res/secrets/customer-secret" ] && pass "customer secret kept" || fail "customer secret deleted"
[ -f "$G_STATE/res/sql-instances/customer-db" ] && pass "customer database kept" || fail "customer database deleted"
[ ! -e "$G_STATE/objects/$STATE_BUCKET/infra/$INFRA_ID" ] && pass "state objects deleted" || fail "state objects left"
[ ! -f "$G_STATE/buckets/$STATE_BUCKET" ] && [ ! -f "$G_STATE/buckets/$BUILD_BUCKET" ] && pass "both buckets deleted" || fail "a bucket is left"
assert_eq "$(cat "$G_STATE/providers/$PROVIDER")" DELETED "provider deleted"
assert_eq "$(cat "$G_STATE/pool")" DELETED "pool deleted (no other provider)"
[ -z "$(ls "$G_STATE/sa")" ] && pass "service accounts deleted" || fail "service accounts left: $(ls "$G_STATE/sa")"
[ ! -f "$G_STATE/custom-role-launchpadGceDeployer" ] && pass "custom role deleted" || fail "custom role left"
assert_contains "$(cat "$G_STATE/calls.log")" "projects remove-iam-policy-binding $PROJECT --member serviceAccount:launchpad-deployer@$PROJECT.iam.gserviceaccount.com --role roles/run.admin --all" "project role bindings removed before the account"
assert_not_contains "$(cat "$G_STATE/sa-bindings")" "subject/infra:$INFRA_ID" "impersonation binding removed"

echo "# a second run is a clean no-op"
STDIN_FILE="" run_script
assert_eq "$LAST_EXIT" 0 "rerun exits 0"
assert_contains "$OUT" "Nothing to delete." "rerun has nothing to delete"
teardown

echo "# another infrastructure still uses the project: shared access stays"
setup; seed_footprint
echo ACTIVE > "$G_STATE/providers/$OTHER_PROVIDER"
run_script LAUNCHPAD_ASSUME_YES=1
assert_eq "$LAST_EXIT" 0 "exits 0"
assert_eq "$(cat "$G_STATE/providers/$PROVIDER")" DELETED "this infrastructure's provider deleted"
assert_eq "$(cat "$G_STATE/providers/$OTHER_PROVIDER")" ACTIVE "the other provider kept"
assert_eq "$(cat "$G_STATE/pool")" ACTIVE "pool kept"
[ -f "$G_STATE/sa/launchpad-deployer@$PROJECT.iam.gserviceaccount.com" ] && pass "deployer kept" || fail "deployer deleted"
[ -f "$G_STATE/buckets/$STATE_BUCKET" ] && pass "state bucket kept" || fail "state bucket deleted"
[ ! -e "$G_STATE/objects/$STATE_BUCKET/infra/$INFRA_ID" ] && pass "only this infrastructure's state deleted" || fail "state left"
assert_contains "$OUT" "other Launchpad infrastructures use" "says why shared objects stay"

echo "# --all removes the shared objects anyway"
SCRIPT_ARGS="--all" run_script LAUNCHPAD_ASSUME_YES=1
assert_eq "$(cat "$G_STATE/pool")" DELETED "--all deletes the pool"
[ -z "$(ls "$G_STATE/sa")" ] && pass "--all deletes the service accounts" || fail "accounts left"
teardown

echo "# --keep-access deletes resources only"
setup; seed_footprint
SCRIPT_ARGS="--keep-access" run_script LAUNCHPAD_ASSUME_YES=1
assert_eq "$LAST_EXIT" 0 "exits 0"
gone container-clusters "$NAME" && pass "cluster deleted" || fail "cluster left"
assert_eq "$(cat "$G_STATE/providers/$PROVIDER")" ACTIVE "provider kept"
[ -f "$G_STATE/buckets/$STATE_BUCKET" ] && pass "buckets kept" || fail "bucket deleted"
teardown

echo "# a bucket with a Launchpad name in another project is never deleted"
setup; seed_footprint
run_script LAUNCHPAD_ASSUME_YES=1 FAKE_GCLOUD_BUCKET_OWNER=999999999999
[ -f "$G_STATE/buckets/$STATE_BUCKET" ] && pass "look-alike state bucket kept" || fail "deleted another project's bucket"
teardown

echo "# a refused delete stops with the permission to fix"
setup; seed_footprint
run_script LAUNCHPAD_ASSUME_YES=1 FAKE_GCLOUD_DENY="clusters delete"
assert_eq "$LAST_EXIT" 1 "permission denied exits 1"
assert_contains "$OUT" "project Owner" "names the role to use"
assert_contains "$OUT" "re-run" "says re-running is safe"
teardown

echo "# verify: leftovers are billable, priced and come with commands"
setup; seed_footprint
SCRIPT_ARGS="--verify" run_script
assert_eq "$LAST_EXIT" 2 "verify exits 2 with billable leftovers"
assert_contains "$OUT" "[BILLABLE ~\$2.40/day] container.cluster $NAME" "cluster priced"
assert_contains "$OUT" "delete: gcloud container clusters delete $NAME --location $REGION --project $PROJECT --quiet" "cluster delete command"
assert_contains "$OUT" "delete: gcloud sql instances patch lp-db0001 --no-deletion-protection" "sql command switches protection off"
assert_contains "$OUT" "RESULT: billable resources remain (~\$5.592/day)" "total per day"
[ ! -f "$G_STATE/deletes.log" ] && pass "verify deleted nothing" || fail "verify deleted something"

echo "# verify --json is the VerifyReport shape"
SCRIPT_ARGS="--verify --json" run_script
assert_eq "$LAST_EXIT" 2 "json verify exits 2"
python3 - "$STATE_DIR/out" <<'PY' && pass "json matches the contract" || fail "json does not match the contract"
import json, sys
r = json.load(open(sys.argv[1]))
assert set(r) == {"ok", "leftovers", "usd_per_day_total", "checked_scopes", "unchecked_scopes", "checked_at", "checker"}, r.keys()
assert r["ok"] is False and r["checker"] == "customer_script" and r["unchecked_scopes"] == []
assert abs(r["usd_per_day_total"] - 5.592) < 1e-9, r["usd_per_day_total"]
kinds = {l["kind"] for l in r["leftovers"]}
assert {"gcp:container.cluster", "gcp:iam.serviceAccount", "gcp:compute.network"} <= kinds, kinds
for l in r["leftovers"]:
    assert set(l) >= {"kind", "id", "name", "location", "billable", "usd_per_day", "owner", "status", "reason", "manual_commands"}
    assert l["status"] == "present" and l["manual_commands"] and l["owner"] in ("terraform", "sweep", "access")
    assert l["billable"] == (l["usd_per_day"] > 0)
sa = [l for l in r["leftovers"] if l["kind"] == "gcp:iam.serviceAccount"]
assert all(not l["billable"] for l in sa)
PY
teardown

echo "# verify: a listing that fails means not clean; an API that is off is clean"
setup
SCRIPT_ARGS="--verify" run_script FAKE_GCLOUD_LIST_FAILS="sql instances list"
assert_eq "$LAST_EXIT" 3 "unreadable scope exits 3"
assert_contains "$OUT" "[UNCHECKED] could not list: sql" "names the unchecked scope"
SCRIPT_ARGS="--verify" run_script FAKE_GCLOUD_API_OFF="redis instances list"
assert_eq "$LAST_EXIT" 0 "a disabled API counts as checked"
assert_contains "$OUT" "RESULT: nothing billable left" "clean project reports nothing left"
SCRIPT_ARGS="--verify" run_script FAKE_GCLOUD_DENY="sql instances list"
assert_eq "$LAST_EXIT" 3 "a permission denial is unchecked, not an API that is off"
teardown

echo "# bad input and truncated downloads run nothing"
setup; seed_footprint
run_script LAUNCHPAD_INFRA_ID=not-a-uuid LAUNCHPAD_ASSUME_YES=1
assert_eq "$LAST_EXIT" 1 "rejects a malformed infrastructure id"
SCRIPT_ARGS="--json" run_script
assert_eq "$LAST_EXIT" 1 "--json without --verify is refused"
head -n -1 "$SH" > "$STATE_DIR/truncated.sh"
set +e
env PATH="$STATE_DIR/bin:$PATH" FAKE_GCLOUD_STATE="$G_STATE" LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_ASSUME_YES=1 \
  "$BASH_BIN" "$STATE_DIR/truncated.sh" >/dev/null 2>&1
set -e
[ ! -f "$G_STATE/calls.log" ] && pass "a truncated script makes no gcloud call" || fail "truncated script ran gcloud"
teardown

echo ""
if [ "$FAILURES" -gt 0 ]; then
  echo "$FAILURES failure(s)"
  exit 1
fi
echo "all GCP teardown script tests passed"
