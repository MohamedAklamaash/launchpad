#!/bin/bash
# Exercises delete_k8s_service_account.sh against a stand-in kubectl with a small cluster model
# (fake_kubectl_cluster.py): --verify and --dry-run make no change, the namespace goes with
# LoadBalancer Services first, Retain volumes are deleted only on consent and through their
# storage driver, a foreign namespace is refused, a stuck namespace is reported (never
# force-finalized) with exit 3, --keep-apps revokes access only, and the JSON report has the
# VerifyReport shape.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DELETE_SH="$REPO_ROOT/app_scripts/delete_k8s_service_account.sh"
INFRA_ID="0193a5b2-7c41-7d3e-9f00-112233445566"
BASH_BIN="$(command -v bash)"
FAILURES=0

pass() { echo "ok - $1"; }
fail() { echo "FAIL - $1"; FAILURES=$((FAILURES + 1)); }
assert_contains() {
  case "$1" in *"$2"*) pass "$3" ;; *) fail "$3 (expected: $2)"; echo "--- actual ---"; echo "$1"; echo "---" ;; esac
}
assert_not_contains() {
  case "$1" in *"$2"*) fail "$3 (did not expect: $2)" ;; *) pass "$3" ;; esac
}
assert_eq() { if [ "$1" = "$2" ]; then pass "$3"; else fail "$3 (expected '$2', got '$1')"; echo "$LAST_LOG"; fi; }

# A namespace with an app, a LoadBalancer Service, a claim on a Delete volume and a claim on a
# Retain volume, plus Launchpad's access objects.
STATE_DIR=""
trap 'rm -rf "$STATE_DIR"' EXIT
seed() {
  [ -z "$STATE_DIR" ] || rm -rf "$STATE_DIR"
  STATE_DIR="$(mktemp -d)"
  mkdir -p "$STATE_DIR/bin"
  cp "$SCRIPT_DIR/fake_kubectl_cluster.py" "$STATE_DIR/bin/kubectl"
  cp "$SCRIPT_DIR/fake_curl.sh" "$STATE_DIR/bin/curl"
  chmod +x "$STATE_DIR/bin/kubectl" "$STATE_DIR/bin/curl"
  python3 - "$STATE_DIR/cluster.json" "$INFRA_ID" "${1-launchpad}" <<'PY'
import json, sys
path, infra, managed = sys.argv[1:]
labels = {"launchpad.dev/infra": infra, "launchpad.dev/managed": "true"}
if managed:
    labels["app.kubernetes.io/managed-by"] = managed
json.dump({
    "namespace": {"name": "launchpad", "phase": "Active", "labels": labels},
    "objects": [
        {"kind": "Deployment", "name": "web"}, {"kind": "Ingress", "name": "web"},
        {"kind": "ConfigMap", "name": "web-nginx"}, {"kind": "ServiceAccount", "name": "launchpad-deployer"},
        {"kind": "Role", "name": "launchpad-deployer"}, {"kind": "RoleBinding", "name": "launchpad-deployer"},
        {"kind": "Secret", "name": "launchpad-deployer-token"},
    ],
    "services": [{"name": "web", "type": "ClusterIP"}, {"name": "web-public", "type": "LoadBalancer"}],
    "pvcs": [{"name": "data", "size": "10Gi", "volume": "pv-data"}, {"name": "keep", "size": "30Gi", "volume": "pv-keep"}],
    "pvs": [
        {"name": "pv-data", "size": "10Gi", "policy": "Delete", "phase": "Bound", "claim_ns": "launchpad"},
        {"name": "pv-keep", "size": "30Gi", "policy": "Retain", "phase": "Bound", "claim_ns": "launchpad"},
        {"name": "pv-other", "size": "5Gi", "policy": "Retain", "phase": "Bound", "claim_ns": "someone-else"},
    ],
    "cluster": [],
}, open(path, "w"))
PY
}
state() { python3 -c "import json,sys; s=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))" "$STATE_DIR/cluster.json" "$1"; }
mutations() { cat "$STATE_DIR/mutations.log" 2>/dev/null || true; }
set_state() { python3 -c "import json,sys; p=sys.argv[1]; s=json.load(open(p)); exec(sys.argv[2]); json.dump(s, open(p,'w'))" "$STATE_DIR/cluster.json" "$1"; }

run() {
  set +e
  env PATH="$STATE_DIR/bin:$PATH" FAKE_CLUSTER_STATE="$STATE_DIR" LAUNCHPAD_RETRY_SLEEP=0 \
    LAUNCHPAD_INFRA_ID="$INFRA_ID" "$@" "$BASH_BIN" "$DELETE_SH" ${ARGS:-} </dev/null >"$STATE_DIR/last.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG="$(cat "$STATE_DIR/last.log")"
}

echo "# --verify is read-only and reports what costs money"
seed
ARGS="--verify --json $STATE_DIR/report.json" run
assert_eq "$LAST_EXIT" 2 "verify exits 2 while billable objects remain"
assert_eq "$(mutations)" "" "verify changes nothing"
assert_contains "$LAST_LOG" '[COSTS MONEY ~$0.60/day] Service launchpad/web-public' "LoadBalancer Service is billable"
assert_contains "$LAST_LOG" "PersistentVolume cluster/pv-keep: volume (30Gi, reclaim policy Retain)" "Retain volume is reported"
assert_not_contains "$LAST_LOG" "pv-other" "another namespace's volume is not reported"
python3 - "$STATE_DIR/report.json" <<'PY' && pass "JSON report has the VerifyReport shape" || fail "JSON report shape"
import json, sys
r = json.load(open(sys.argv[1]))
assert r["checker"] == "customer_script" and r["ok"] is False, r
assert set(r) >= {"ok", "leftovers", "usd_per_day_total", "checked_scopes", "unchecked_scopes", "checked_at", "checker"}
kinds = {(x["kind"], x["name"]) for x in r["leftovers"]}
assert ("Service", "web-public") in kinds and ("PersistentVolume", "pv-keep") in kinds and ("Namespace", "launchpad") in kinds
assert all(set(x) >= {"kind", "id", "name", "location", "billable", "usd_per_day", "status", "reason", "manual_commands"} for x in r["leftovers"])
assert {x["status"] for x in r["leftovers"] if x["name"] == "pv-keep"} == {"retained"}
assert r["usd_per_day_total"] > 0.6
PY

python3 -I - "$STATE_DIR/report.json" "$REPO_ROOT/deployment-services/infrastructure-service" <<'PY' \
  && pass "JSON report round-trips through Launchpad's VerifyReport.from_dict" || fail "VerifyReport contract"
import json, sys
sys.path.insert(0, sys.argv[2])
from api.cloud_providers.teardown import VerifyReport
raw = json.load(open(sys.argv[1]))
report = VerifyReport.from_dict(raw)
assert report.checker == "customer_script"
assert report.ok == raw["ok"] and report.usd_per_day_total == raw["usd_per_day_total"], (report.to_dict(), raw)
assert [r.id for r in report.leftovers] == [r["id"] for r in raw["leftovers"]]
assert {r.status for r in report.leftovers} <= {"present", "retained", "manual", "deleted", "failed"}
PY

echo "# --dry-run lists exactly what would go and changes nothing"
seed
ARGS="--dry-run" run
assert_eq "$LAST_EXIT" 0 "dry run succeeds"
assert_eq "$(mutations)" "" "dry run changes nothing"
assert_contains "$LAST_LOG" "deployment/web" "dry run lists the app"
assert_contains "$LAST_LOG" "LoadBalancer Service (deleted first, releases its address): web-public" "dry run lists the load balancer"
assert_contains "$LAST_LOG" "volume pv-keep (30Gi, reclaim policy Retain): outlives the namespace; asked separately" "dry run flags the Retain volume"

echo "# confirmation and ownership guards"
seed
run
assert_eq "$LAST_EXIT" 1 "no terminal and no --yes: refuses"
assert_eq "$(mutations)" "" "refused run changes nothing"
seed ""
ARGS="--yes" run
assert_eq "$LAST_EXIT" 1 "a namespace without the managed-by label is refused"
assert_contains "$LAST_LOG" "was not created by create_k8s_service_account.sh" "explains the refusal"
assert_eq "$(mutations)" "" "foreign namespace untouched"
seed
ARGS="--yes" run LAUNCHPAD_INFRA_ID=0193a5b2-0000-7000-8000-000000000000
assert_eq "$LAST_EXIT" 1 "another infrastructure's namespace is refused"
assert_eq "$(mutations)" "" "other infra's namespace untouched"
seed
ARGS="--yes" run LAUNCHPAD_NAMESPACE=kube-system
assert_eq "$LAST_EXIT" 1 "kube-system is refused"

echo "# full removal, Retain volume kept without consent"
seed
ARGS="--yes" run
assert_eq "$LAST_EXIT" 2 "a kept Retain volume is still billable: exit 2"
first_two="$(mutations | head -2 | tr '\n' '|')"
assert_eq "$first_two" "-n launchpad delete service web-public --wait=false|delete namespace launchpad --wait=false|" \
  "LoadBalancer Service is deleted before the namespace"
assert_eq "$(state 's["namespace"]')" "None" "namespace gone"
assert_eq "$(state '[v["name"] for v in s["pvs"]]')" "['pv-keep', 'pv-other']" "Delete volume went with its claim; Retain volume kept"
assert_contains "$LAST_LOG" "kept volume pv-keep" "says the Retain volume was kept"
ARGS="--verify --json $STATE_DIR/kept.json" run
assert_eq "$(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["ok"], [(x["name"], x["status"]) for x in r["leftovers"]])' "$STATE_DIR/kept.json")" \
  "True [('pv-keep', 'retained')]" "a Retain volume kept on purpose is listed but does not block the certificate"

echo "# full removal with --delete-retained-volumes: nothing left"
seed
ARGS="--yes --delete-retained-volumes --json $STATE_DIR/final.json" run
assert_eq "$LAST_EXIT" 0 "clean removal exits 0"
assert_contains "$(mutations)" 'patch persistentvolume pv-keep --type=merge -p {"spec":{"persistentVolumeReclaimPolicy":"Delete"}}' \
  "Retain volume is switched to Delete so the driver removes the disk"
assert_eq "$(state '[v["name"] for v in s["pvs"]]')" "['pv-other']" "only the other namespace's volume remains"
assert_contains "$LAST_LOG" "RESULT: nothing left." "certificate line"
assert_eq "$(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["ok"], r["leftovers"], r["unchecked_scopes"])' "$STATE_DIR/final.json")" \
  "True [] []" "JSON certificate says ok with no leftovers"
ARGS="--yes" run
assert_eq "$LAST_EXIT" 0 "a second run is a no-op (idempotent)"

echo "# a static Retain volume no driver deletes is reported with its disk"
seed
set_state 's["pvs"][1]["static"] = True'
ARGS="--yes --delete-retained-volumes --timeout 1" run
assert_eq "$LAST_EXIT" 2 "static volume left: exit 2"
assert_contains "$LAST_LOG" "disk: disk.csi.example.com vol-pv-keep" "names the disk behind it"

echo "# stuck namespace: reported, never force-finalized"
seed
set_state 's["stuck"] = True; s["objects"].append({"kind": "ConfigMap", "name": "held", "finalizers": ["example.com/hold"]})'
ARGS="--yes --timeout 0" run
assert_eq "$LAST_EXIT" 3 "stuck namespace exits 3"
assert_contains "$LAST_LOG" "still terminating" "says the namespace is stuck"
assert_contains "$LAST_LOG" "NamespaceFinalizersRemaining" "shows Kubernetes' reason"
assert_contains "$LAST_LOG" "configmap/held: [\"example.com/hold\"]" "names the object holding it"
assert_contains "$LAST_LOG" "kubectl -n launchpad patch configmap/held --type=merge -p '{\"metadata\":{\"finalizers\":null}}'" \
  "prints the exact manual command"
assert_not_contains "$(mutations)" "finalizers" "never removes a finalizer itself"
assert_not_contains "$(mutations)" "persistentvolume" "does not touch volumes while the namespace is stuck"
set_state 's["stuck"] = False; s["namespace"] = None; s["objects"] = []; s["services"] = []; s["pvcs"] = []; s["pvs"] = [v for v in s["pvs"] if v["name"] != "pv-data"]'
ARGS="--yes --delete-retained-volumes --timeout 0" run
assert_eq "$LAST_EXIT" 0 "a re-run after the holder's controller finished ends clean"

echo "# --keep-apps revokes access only"
seed
ARGS="--keep-apps --yes" run
assert_eq "$LAST_EXIT" 0 "revoke succeeds"
assert_contains "$(mutations)" "-n launchpad delete serviceaccount launchpad-deployer" "deletes the ServiceAccount"
assert_not_contains "$(mutations)" "delete namespace" "keeps the namespace"
assert_eq "$(state '[o["name"] for o in s["objects"]]')" "['web', 'web', 'web-nginx']" "apps stay, access objects gone"

echo "# labelled cluster-wide strays are found and removed"
seed
set_state 's["cluster"] = ["clusterrole/launchpad-extra"]'
ARGS="--verify" run
assert_contains "$LAST_LOG" "clusterrole cluster/launchpad-extra: labelled launchpad.dev/infra=$INFRA_ID" "verify reports the stray"
ARGS="--yes --delete-retained-volumes" run
assert_contains "$(mutations)" "delete clusterrole/launchpad-extra" "removal deletes the stray"
assert_eq "$LAST_EXIT" 0 "and ends clean"

echo "# --report-to sends the certificate to Launchpad; the token never reaches argv or output"
REPORT_URL="https://launchpad.example/api/infrastructures/nuke/customer-report"
REPORT_TOKEN="rtok-never-printed-0123456789"
LOGS="$(mktemp -d)"
trap 'rm -rf "$STATE_DIR" "$LOGS"' EXIT
report_env=(LAUNCHPAD_REPORT_TOKEN="$REPORT_TOKEN" FAKE_CURL_LOG="$LOGS/curl-body.log"
            FAKE_CURL_ARGV_LOG="$LOGS/curl-argv.log" FAKE_CURL_HEADERS_LOG="$LOGS/curl-headers.log")
seed; rm -f "${LOGS:?}"/*
ARGS="--verify --report-to $REPORT_URL" run "${report_env[@]}" FAKE_CURL_CODE=200
assert_eq "$LAST_EXIT" 2 "a delivered report keeps the check's exit code"
assert_contains "$LAST_LOG" "Launchpad stored the report" "says the report was stored"
assert_eq "$(cat "$LOGS/curl-headers.log")" "X-Launchpad-Report-Token: $REPORT_TOKEN" "token travels in the header file"
assert_not_contains "$(cat "$LOGS/curl-argv.log")" "$REPORT_TOKEN" "token is not on curl's command line"
assert_not_contains "$LAST_LOG" "$REPORT_TOKEN" "token is not printed"
python3 - "$LOGS/curl-body.log" "$INFRA_ID" <<'PY' && pass "body is {infra_id, report}" || fail "report body shape"
import json, sys
body = json.loads(open(sys.argv[1]).read())
assert body["infra_id"] == sys.argv[2] and body["report"]["checker"] == "customer_script", body
assert body["report"]["ok"] is False and body["report"]["leftovers"], body
PY
seed; rm -f "${LOGS:?}"/*
ARGS="--yes --delete-retained-volumes --report-to $REPORT_URL" run "${report_env[@]}" FAKE_CURL_CODE=200
assert_eq "$LAST_EXIT" 0 "full removal with a delivered report exits 0"
assert_eq "$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).read())["report"]["ok"])' "$LOGS/curl-body.log")" \
  "True" "the delivered certificate says nothing left"
seed; rm -f "${LOGS:?}"/*
ARGS="--verify --report-to $REPORT_URL" run "${report_env[@]}" FAKE_CURL_CODE=401 FAKE_CURL_BODY='{"error": "Report token expired"}'
assert_eq "$LAST_EXIT" 4 "a refused report exits 4"
assert_contains "$LAST_LOG" "Report token expired" "shows Launchpad's reason"
seed; rm -f "${LOGS:?}"/*
ARGS="--yes --report-to http://launchpad.example/x" run "${report_env[@]}"
assert_eq "$LAST_EXIT" 1 "a plain-http report URL is refused"
assert_eq "$(mutations)" "" "refused before any change"
ARGS="--yes --report-to $REPORT_URL" run
assert_eq "$LAST_EXIT" 1 "--report-to without LAUNCHPAD_REPORT_TOKEN is refused"
assert_eq "$(mutations)" "" "missing token refused before any change"

echo "# cluster-wide discovery access (policy v3 --discovery)"
assert_eq "$(sed -n 's/^DISCOVERY_ROLE="\(.*\)"$/\1/p' "$DELETE_SH")" \
  "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["names"]["cluster_role"])' \
     "$REPO_ROOT/deployment-services/infrastructure-service/api/cloud_providers/byo/policy.json")" \
  "the script's ClusterRole name is policy.json names.cluster_role"
seed
set_state 's["discovery"] = ["launchpad/launchpad-deployer"]'
ARGS="--verify" run
assert_contains "$LAST_LOG" "clusterrolebinding cluster/launchpad-discovery: cluster-wide read-only access granted to launchpad/launchpad-deployer" \
  "verify reports discovery access bound to this namespace"
ARGS="--keep-apps --yes" run
assert_contains "$(mutations)" "delete clusterrolebinding,clusterrole launchpad-discovery --ignore-not-found" "--keep-apps removes discovery access"
assert_eq "$(state '"discovery" in s')" "False" "discovery binding gone after revoke"
seed
set_state 's["discovery"] = ["launchpad/launchpad-deployer"]'
ARGS="--yes --delete-retained-volumes" run
assert_eq "$LAST_EXIT" 0 "full removal with discovery ends clean"
assert_eq "$(state '"discovery" in s')" "False" "full removal deletes discovery access"
seed
set_state 's["discovery"] = ["other-ns/launchpad-deployer"]'
ARGS="--yes --delete-retained-volumes" run
assert_eq "$(state '"discovery" in s')" "True" "another connection's discovery access is left alone"
assert_not_contains "$LAST_LOG" "launchpad-discovery" "and not reported as ours"

echo "# unreachable cluster and mock"
seed
ARGS="--verify" run FAKE_CLUSTER_UNREACHABLE=1
assert_eq "$LAST_EXIT" 1 "unreachable cluster is a setup error, not a clean report"
seed
ARGS="--mock --json $STATE_DIR/mock.json" run
assert_eq "$LAST_EXIT" 0 "mock run succeeds"
assert_eq "$(cat "$STATE_DIR/calls.log" 2>/dev/null | wc -l)" "0" "mock makes no kubectl call"

echo ""
if [ "$FAILURES" -gt 0 ]; then
  echo "$FAILURES failure(s)"
  exit 1
fi
echo "all passed"
