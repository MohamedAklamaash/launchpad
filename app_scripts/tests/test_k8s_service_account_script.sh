#!/bin/bash
# Exercises create_k8s_service_account.sh against a stubbed `kubectl` (fake_kubectl.sh) and
# `curl` (fake_curl.sh): the Role is exactly the policy data and namespace-scoped, reruns apply
# the same manifests, preflight failures change nothing, mock and dry-run make no cluster
# changes, the callback payload is the contract shape, and the token and registry password reach
# only the callback body (never stdout, kubectl argv or curl argv).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
K8S_SH="$REPO_ROOT/app_scripts/create_k8s_service_account.sh"
POLICY="$REPO_ROOT/deployment-services/infrastructure-service/api/cloud_providers/byo/policy.json"
CALLBACK_URL="https://launchpad.example/api/infrastructures/onboarding/callback"
INFRA_ID="0193a5b2-7c41-7d3e-9f00-112233445566"
SA_TOKEN="eyJhbGciOiJSUzI1NiJ9.fake-sa-token.sig-never-printed"
REGISTRY_PASSWORD="registry-password-never-printed"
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
assert_eq() { if [ "$1" = "$2" ]; then pass "$3"; else fail "$3 (expected '$2', got '$1')"; fi; }
assert_exit_zero() { if [ "$LAST_EXIT" = 0 ]; then pass "$1"; else fail "$1 (exit $LAST_EXIT)"; echo "$LAST_LOG"; fi; }
assert_exit_nonzero() { if [ "$LAST_EXIT" != 0 ]; then pass "$1"; else fail "$1 (exit 0)"; fi; }

setup() {
  STATE_DIR="$(mktemp -d)"
  TMP_BIN="$STATE_DIR/bin"
  mkdir -p "$TMP_BIN" "$STATE_DIR/kubectl" "$STATE_DIR/tmp"
  cp "$SCRIPT_DIR/fake_kubectl.sh" "$TMP_BIN/kubectl"
  cp "$SCRIPT_DIR/fake_curl.sh" "$TMP_BIN/curl"
  chmod +x "$TMP_BIN/kubectl" "$TMP_BIN/curl"
}
teardown() { rm -rf "$STATE_DIR"; }

run_script() {
  set +e
  env PATH="$TMP_BIN:$PATH" TMPDIR="$STATE_DIR/tmp" FAKE_KUBECTL_STATE="$STATE_DIR/kubectl" \
    FAKE_CURL_LOG="$STATE_DIR/curl.log" FAKE_CURL_ARGV_LOG="$STATE_DIR/curl-argv.log" \
    FAKE_CURL_HEADERS_LOG="$STATE_DIR/curl-headers.log" LAUNCHPAD_RETRY_SLEEP=0 \
    "$@" "$BASH_BIN" "$K8S_SH" ${SCRIPT_ARGS:-} >"$STATE_DIR/last-run.log" 2>&1
  LAST_EXIT=$?
  set -e
  LAST_LOG="$(cat "$STATE_DIR/last-run.log")"
}
run_onboard() {
  run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
    LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_CLUSTER_ID=prod-eu LAUNCHPAD_COMPUTE_TYPE=byo_k8s \
    LAUNCHPAD_REGISTRY=ghcr.io/acme/launchpad LAUNCHPAD_REGISTRY_USERNAME=acme-bot \
    LAUNCHPAD_REGISTRY_PASSWORD="$REGISTRY_PASSWORD" "$@"
}
kubectl_calls() { cat "$STATE_DIR/kubectl/calls.log" 2>/dev/null || true; }
applied() { cat "$STATE_DIR/kubectl/applied.yaml" 2>/dev/null || true; }
payload() { cat "$STATE_DIR/curl.log" 2>/dev/null || true; }
json() { python3 -c 'import json,sys; d=json.loads(sys.stdin.read().splitlines()[-1]); print(eval(sys.argv[1], {"d": d}))' "$1"; }

expected_rules() {
  python3 - "$POLICY" "${1:-rules}" <<'PY'
import json, sys
policy = json.load(open(sys.argv[1]))
rules = policy["rules"] if sys.argv[2] == "rules" else policy["discovery"]["cluster_rules"]
for rule in rules:
    print(f'- apiGroups: {json.dumps([rule["api_group"]])}')
    print(f'  resources: {json.dumps(sorted(rule["resources"]))}')
    print(f'  verbs: {json.dumps(sorted(rule["verbs"]))}')
    if rule.get("resource_names"):
        print(f'  resourceNames: {json.dumps(sorted(rule["resource_names"]))}')
PY
}

echo "# onboarding: manifests, payload, secrets stay out of argv and stdout"
setup
run_onboard
assert_exit_zero "onboarding run succeeds"
role_rules="$(applied | awk '/^kind: Role$/{r=1} r&&/^rules:$/{p=1;next} p&&/^---$/{exit} p')"
assert_eq "$role_rules" "$(expected_rules)" "Role rules are exactly the policy data"
sa_uid="7d2f9c4e-1b3a-4c5d-8e6f-0a1b2c3d4e5f"
owned="$(applied | awk -v uid="$sa_uid" '/^kind: /{kind=$2} /^  name: /{name=$2} $0=="      uid: "uid{print kind"/"name}' | LC_ALL=C sort | tr '\n' ' ')"
assert_eq "$owned" "Role/launchpad-deployer RoleBinding/launchpad-deployer Secret/launchpad-deployer-token Secret/launchpad-registry " \
  "Role, RoleBinding, token and pull secret are owned by the ServiceAccount (one delete revokes all access)"
for kind in Namespace ServiceAccount Role RoleBinding Secret; do
  labelled="$(applied | awk -v k="$kind" -v id="$INFRA_ID" '/^kind: /{cur=$2; m=0; i=0} cur==k && /launchpad.dev\/managed: "true"/{m=1} cur==k && index($0, "launchpad.dev/infra: \"" id "\""){i=1} cur==k && m && i {print "yes"; exit}')"
  assert_eq "$labelled" "yes" "$kind carries launchpad.dev/managed and launchpad.dev/infra labels"
done
assert_contains "$(kubectl_calls)" "get serviceaccount launchpad-deployer -o jsonpath={.metadata.uid}" "reads the ServiceAccount uid before applying owned objects"
assert_not_contains "$(applied)" "ClusterRole" "no ClusterRole or ClusterRoleBinding"
assert_contains "$(applied)" "kind: Namespace
metadata:
  name: launchpad" "default namespace is launchpad"
assert_contains "$(applied)" "type: kubernetes.io/service-account-token" "token Secret bound to the ServiceAccount"
assert_contains "$(applied)" "automountServiceAccountToken: false" "ServiceAccount does not automount into pods"
dockercfg="$(applied | awk '/\.dockerconfigjson:/{print $2}' | base64 -d)"
assert_contains "$dockercfg" '"ghcr.io"' "pull secret is keyed by the registry host"
auth="$(printf '%s' "$dockercfg" | python3 -c 'import json,sys,base64; print(base64.b64decode(json.load(sys.stdin)["auths"]["ghcr.io"]["auth"]).decode())')"
assert_eq "$auth" "acme-bot:$REGISTRY_PASSWORD" "pull secret carries the registry credential"
assert_eq "$(payload | json 'd["provider"]')" "byo" "payload provider is byo"
assert_eq "$(payload | json 'd["account_id"]')" "prod-eu" "payload account_id is the cluster name"
assert_eq "$(payload | json 'd["identity"]["server"]')" "https://k8s.acme.example:6443" "server from the kubeconfig"
assert_eq "$(payload | json 'd["identity"]["namespace"]')" "launchpad" "namespace reported"
assert_eq "$(payload | json 'd["identity"]["ingress_class"]')" "nginx" "default IngressClass detected"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "ingress-nginx" "controller namespace detected from the class"
assert_eq "$(payload | json 'd["identity"]["cluster_uid"]')" "5b0c6e1a-6d4e-4b8f-9a0e-1f2e3d4c5b6a" "kube-system UID reported"
assert_eq "$(payload | json 'd["identity"]["registry"]')" "ghcr.io/acme/launchpad" "registry reported"
assert_eq "$(payload | json 'd["identity"]["discovery"]')" "False" "discovery off by default"
assert_eq "$(payload | json 'd["credentials"]["token"]')" "$SA_TOKEN" "token decoded into the callback body"
assert_eq "$(payload | json 'd["credentials"]["registry_password"]')" "$REGISTRY_PASSWORD" "registry password in the body"
assert_eq "$(payload | json 'd["policy_version"]')" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$POLICY")" "policy version reported"
assert_eq "$(payload | json 'd["mock"]')" "False" "real run is not mock"
assert_not_contains "$LAST_LOG" "$SA_TOKEN" "token never printed"
assert_not_contains "$LAST_LOG" "$REGISTRY_PASSWORD" "registry password never printed"
assert_not_contains "$(kubectl_calls)" "$REGISTRY_PASSWORD" "registry password never in kubectl argv"
assert_not_contains "$(cat "$STATE_DIR/curl-argv.log")" "$SA_TOKEN" "token never in curl argv"
assert_eq "$(find "$STATE_DIR/tmp" -mindepth 1 | wc -l | tr -d ' ')" "0" "temporary files removed"
first_apply="$(applied)"
run_onboard
assert_exit_zero "second run succeeds"
second_apply="$(applied | tail -n +"$(( $(printf '%s\n' "$first_apply" | wc -l) + 1 ))")"
assert_eq "$second_apply" "$first_apply" "rerun applies the same manifests (idempotent)"
teardown

echo "# options"
setup
run_onboard LAUNCHPAD_NAMESPACE=apps-prod LAUNCHPAD_INGRESS_CLASS=webapprouting.kubernetes.azure.com \
  LAUNCHPAD_INGRESS_NAMESPACE=app-routing-system LAUNCHPAD_API_SERVER=https://api.acme.example LAUNCHPAD_K8S_CONTEXT=prod
assert_exit_zero "custom namespace, class, ingress namespace, server and context"
assert_eq "$(payload | json 'd["identity"]["namespace"]')" "apps-prod" "custom namespace"
assert_eq "$(payload | json 'd["identity"]["ingress_class"]')" "webapprouting.kubernetes.azure.com" "dotted IngressClass accepted"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "app-routing-system" "ingress namespace reported"
assert_eq "$(payload | json 'd["identity"]["server"]')" "https://api.acme.example" "API server override"
assert_contains "$(kubectl_calls)" "--context prod apply" "context passed to every cluster call"
teardown

setup
run_onboard LAUNCHPAD_REGISTRY= LAUNCHPAD_REGISTRY_USERNAME= LAUNCHPAD_REGISTRY_PASSWORD=
assert_exit_zero "no registry yet is allowed"
assert_eq "$(payload | json 'd["identity"]["registry"]')" "None" "registry null"
assert_not_contains "$(applied)" "dockerconfigjson" "no pull secret without a registry"
teardown

echo "# preflight refusals change nothing"
for case_ in "FAKE_KUBECTL_DENY=create roles|cannot 'create roles" \
             "FAKE_KUBECTL_UNREACHABLE=1|Cannot reach the cluster" \
             "FAKE_KUBECTL_INGRESS_CLASSES=a false
b false|No default IngressClass" \
             "FAKE_KUBECTL_INGRESS_CLASSES=|No default IngressClass" \
             "LAUNCHPAD_NAMESPACE=kube-system|namespace of its own" \
             "LAUNCHPAD_NAMESPACE=Bad_NS|must be a DNS label" \
             "FAKE_KUBECTL_SERVER=http://k8s.acme.example|must be https" \
             "LAUNCHPAD_REGISTRY_PASSWORD=|set LAUNCHPAD_REGISTRY_PASSWORD or run the command in an interactive terminal" \
             "LAUNCHPAD_REGISTRY_USERNAME=|needs LAUNCHPAD_REGISTRY_USERNAME" \
             "LAUNCHPAD_CLUSTER_ID=|LAUNCHPAD_CLUSTER_ID is missing" \
             "FAKE_KUBECTL_FOREIGN_NAMESPACE=launchpad|already exists and this script did not create it" \
             "LAUNCHPAD_CALLBACK_URL=http://evil.example/cb|must be https" \
             "LAUNCHPAD_COMPUTE_TYPE=eks|must be byo_k8s"; do
  setup
  run_onboard "${case_%%|*}"
  assert_exit_nonzero "refused: ${case_%%|*}"
  assert_contains "$LAST_LOG" "${case_#*|}" "explains: ${case_#*|}"
  assert_eq "$(applied)" "" "nothing applied: ${case_%%|*}"
  assert_eq "$(payload)" "" "no callback: ${case_%%|*}"
  teardown
done

setup
run_onboard FAKE_KUBECTL_INGRESS_CONTROLLER=example.com/custom
assert_exit_zero "an unknown controller is not fatal"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "None" "unknown controller: no ingress namespace"
assert_contains "$LAST_LOG" "set LAUNCHPAD_INGRESS_NAMESPACE if your CNI enforces NetworkPolicy" "says what to set"
teardown

setup
run_onboard FAKE_KUBECTL_INGRESS_CLASSES="traefik false"
assert_exit_zero "the only IngressClass is used when none is default"
assert_eq "$(payload | json 'd["identity"]["ingress_class"]')" "traefik" "single class picked"
teardown

echo "# ingress controller namespace: found by pod label first (k3s runs Traefik in kube-system), fixed name second"
setup
run_onboard FAKE_KUBECTL_INGRESS_CLASSES="traefik true" FAKE_KUBECTL_INGRESS_CONTROLLER=traefik.io/ingress-controller \
  FAKE_KUBECTL_INGRESS_POD_NAMESPACE=kube-system
assert_exit_zero "traefik in kube-system"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "kube-system" "controller namespace found by pod label"
assert_contains "$(kubectl_calls)" "get pods --all-namespaces -l app.kubernetes.io/name=traefik" "pods looked up by the controller's label"
assert_contains "$LAST_LOG" "Ingress traffic:  kube-system" "reports the detected namespace"
teardown

setup
run_onboard FAKE_KUBECTL_INGRESS_CLASSES="traefik true" FAKE_KUBECTL_INGRESS_CONTROLLER=traefik.io/ingress-controller
assert_exit_zero "traefik without labelled pods"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "traefik" "falls back to the chart's usual namespace when it exists"
teardown

setup
run_onboard FAKE_KUBECTL_INGRESS_CLASSES="haproxy true" FAKE_KUBECTL_INGRESS_CONTROLLER=haproxy.org/ingress-controller/haproxy
assert_exit_zero "known controller, no pods, no usual namespace"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "None" "no namespace invented"
assert_contains "$LAST_LOG" "set LAUNCHPAD_INGRESS_NAMESPACE if your CNI enforces NetworkPolicy" "says what to set"
teardown

setup
run_onboard FAKE_KUBECTL_INGRESS_POD_NAMESPACE="Bad Namespace"
assert_exit_zero "a pod namespace that is not a DNS label is ignored"
assert_eq "$(payload | json 'd["identity"]["ingress_namespace"]')" "ingress-nginx" "falls back past an unusable pod namespace"
echo "# in-cluster builds: AppArmor node images are named at connect time, not at the first build"
setup
run_onboard FAKE_KUBECTL_NODE_OS=$'Ubuntu 24.04.1 LTS\nUbuntu 24.04.1 LTS'
assert_exit_zero "AppArmor nodes do not block connecting"
assert_contains "$LAST_LOG" "In-cluster builds: NOT AVAILABLE on 2 of 2 nodes: AppArmor node image (Ubuntu 24.04.1 LTS)" "names the AppArmor node image and the count"
assert_contains "$LAST_LOG" "Deploys work; images must be built elsewhere" "says what still works and what to do"
teardown
setup
run_onboard
assert_exit_zero "non-AppArmor nodes"
assert_contains "$LAST_LOG" "In-cluster builds: no AppArmor node image seen" "no warning on Amazon Linux nodes"
teardown
setup
run_onboard FAKE_KUBECTL_NODE_OS=
assert_exit_zero "unreadable node OS"
assert_contains "$LAST_LOG" "In-cluster builds: node OS not readable" "unreadable node OS is said, not guessed"
teardown

setup
run_onboard FAKE_KUBECTL_NO_TOKEN=1
assert_exit_nonzero "no token issued fails"
assert_contains "$LAST_LOG" "did not issue a token" "explains the missing token"
assert_eq "$(payload)" "" "no callback without a token"
teardown

echo "# callback failure"
setup
run_onboard FAKE_CURL_CODE=403 FAKE_CURL_BODY='{"error":"Onboarding token already used"}'
assert_exit_nonzero "rejected callback fails"
assert_contains "$LAST_LOG" "Onboarding token already used" "server error shown"
assert_not_contains "$LAST_LOG" "$SA_TOKEN" "token not printed on failure"
teardown

echo "# dry run and mock"
setup
SCRIPT_ARGS=--dry-run run_onboard
assert_exit_zero "dry run succeeds"
assert_not_contains "$(kubectl_calls)" "apply" "dry run applies nothing"
assert_contains "$LAST_LOG" "kind: Role" "dry run shows the Role"
assert_contains "$LAST_LOG" "contents hidden" "dry run hides the pull secret"
assert_not_contains "$LAST_LOG" "$REGISTRY_PASSWORD" "dry run never prints the password"
assert_eq "$(payload)" "" "dry run makes no callback"
teardown

setup
SCRIPT_ARGS=--mock run_onboard LAUNCHPAD_REGISTRY= LAUNCHPAD_REGISTRY_USERNAME= LAUNCHPAD_REGISTRY_PASSWORD=
assert_exit_zero "mock run succeeds"
assert_eq "$(kubectl_calls)" "" "mock makes no kubectl calls"
assert_eq "$(payload | json 'd["mock"]')" "True" "mock flagged"
assert_eq "$(payload | json 'd["credentials"]["token"]')" "None" "mock sends no token"
assert_eq "$(payload | json 'd["identity"]["server"]')" "https://prod-eu.k8s.mock.invalid" "mock server"
teardown

echo "# optional cluster-wide read-only discovery"
setup
SCRIPT_ARGS=--discovery run_onboard
assert_exit_zero "--discovery run succeeds"
cluster_rules="$(applied | awk '/^kind: ClusterRole$/{r=1} r&&/^rules:$/{p=1;next} p&&/^---$/{exit} p')"
assert_eq "$cluster_rules" "$(expected_rules discovery)" "ClusterRole rules are exactly the discovery policy data"
assert_not_contains "$cluster_rules" "secrets" "discovery ClusterRole never names secrets"
assert_not_contains "$cluster_rules" "configmaps" "discovery ClusterRole never names configmaps"
for verb in create delete patch update watch; do
  assert_not_contains "$cluster_rules" "\"$verb\"" "discovery ClusterRole has no $verb verb"
done
assert_contains "$(applied)" "kind: ClusterRoleBinding" "ClusterRoleBinding applied"
assert_contains "$(applied | awk '/^kind: ClusterRoleBinding$/{p=1} p')" "    name: launchpad-deployer
    namespace: launchpad" "ClusterRoleBinding binds the same ServiceAccount"
assert_contains "$(applied | awk '/^kind: ClusterRole$/{p=1} p&&/^---$/{exit} p')" 'launchpad.dev/managed: "true"' "ClusterRole carries the managed label"
assert_not_contains "$(applied | awk '/^kind: ClusterRole$/{p=1} p&&/^---$/{exit} p')" "ownerReferences" "cluster-scoped objects carry no namespaced owner"
assert_contains "$(kubectl_calls)" "auth can-i create clusterroles" "checks it may create ClusterRoles first"
assert_eq "$(payload | json 'd["identity"]["discovery"]')" "True" "payload reports discovery on"
assert_contains "$LAST_LOG" "cluster-wide, read only" "summary names the cluster-wide read access"
teardown

setup
run_onboard FAKE_KUBECTL_EXISTING_CLUSTERROLE=1
assert_exit_zero "a run without the flag keeps an earlier --discovery choice"
assert_contains "$(applied)" "kind: ClusterRole" "existing ClusterRole is converged to the current rules"
assert_eq "$(payload | json 'd["identity"]["discovery"]')" "True" "kept discovery is reported"
teardown

setup
SCRIPT_ARGS=--no-discovery run_onboard FAKE_KUBECTL_EXISTING_CLUSTERROLE=1
assert_exit_zero "--no-discovery succeeds"
assert_not_contains "$(applied)" "kind: ClusterRole" "--no-discovery applies no ClusterRole"
assert_contains "$(cat "$STATE_DIR/kubectl/deleted.log")" "clusterrolebinding,clusterrole launchpad-discovery" "--no-discovery deletes the ClusterRole and its binding"
assert_eq "$(payload | json 'd["identity"]["discovery"]')" "False" "payload reports discovery off"
teardown

setup
run_onboard
assert_not_contains "$(cat "$STATE_DIR/kubectl/deleted.log" 2>/dev/null || true)" "clusterrole" "nothing to remove when discovery was never on"
teardown

setup
SCRIPT_ARGS=--discovery run_onboard FAKE_KUBECTL_FOREIGN_CLUSTERROLE=1
assert_exit_nonzero "a foreign ClusterRole of our name is refused"
assert_contains "$LAST_LOG" "already exists and this script did not create it" "explains the foreign ClusterRole"
assert_eq "$(applied)" "" "nothing applied when the ClusterRole is foreign"
teardown

setup
SCRIPT_ARGS=--discovery run_onboard FAKE_KUBECTL_DENY="create clusterroles"
assert_exit_nonzero "--discovery without cluster-admin rights is refused"
assert_contains "$LAST_LOG" "which --discovery needs" "explains the missing ClusterRole right"
assert_eq "$(applied)" "" "nothing applied without the ClusterRole right"
teardown

setup
SCRIPT_ARGS="--discovery --dry-run" run_onboard
assert_exit_zero "discovery dry run succeeds"
assert_contains "$LAST_LOG" "kind: ClusterRole" "dry run shows the ClusterRole"
assert_not_contains "$(kubectl_calls)" "apply" "discovery dry run applies nothing"
teardown

setup
SCRIPT_ARGS="--mock --discovery" run_onboard LAUNCHPAD_REGISTRY= LAUNCHPAD_REGISTRY_USERNAME= LAUNCHPAD_REGISTRY_PASSWORD=
assert_exit_zero "mock discovery run succeeds"
assert_eq "$(kubectl_calls)" "" "mock discovery makes no kubectl calls"
assert_eq "$(payload | json 'd["identity"]["discovery"]')" "True" "mock reports the discovery choice"
teardown

echo "# policy refresh with a script API key"
setup
run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_API_KEY=lp_key_secret \
  LAUNCHPAD_CLUSTER_ID=prod-eu
assert_exit_zero "refresh succeeds"
assert_contains "$(applied)" "kind: Role" "refresh re-applies the Role"
assert_eq "$(payload | json 'd["script"]')" "create_k8s_service_account.sh" "refresh names the script"
assert_eq "$(payload | json 'd["discovery"]')" "False" "refresh reports discovery off"
teardown

setup
SCRIPT_ARGS=--discovery run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_API_KEY=lp_key_secret \
  LAUNCHPAD_CLUSTER_ID=prod-eu
assert_exit_zero "refresh with --discovery succeeds"
assert_contains "$(applied)" "kind: ClusterRole" "refresh with --discovery creates the ClusterRole"
assert_eq "$(payload | json 'd["discovery"]')" "True" "refresh reports discovery on"
assert_eq "$(payload | json '"credentials" in d')" "False" "refresh sends no credentials"
assert_not_contains "$(payload)" "$SA_TOKEN" "refresh never sends the token"
assert_contains "$(cat "$STATE_DIR/curl-headers.log")" "X-API-Key: lp_key_secret" "API key sent as a header"
assert_not_contains "$(cat "$STATE_DIR/curl-argv.log")" "lp_key_secret" "API key never in curl argv"
teardown

echo "# agent mode: no token leaves the cluster; the agent is installed from Launchpad's reply"
setup
AGENT_TOKEN="lpa_agent-token-never-printed_0123456789abcdef"
AGENT_BODY='{"status":"accepted","infrastructure_id":"'"$INFRA_ID"'","is_cloud_authenticated":true,"agent":{"token":"'"$AGENT_TOKEN"'","public_key":"cHVibGljLWtleQ==","image":"registry.example/launchpad-k8s-agent:v1","rules":{"namespace_rules":[],"cluster_rules":[]}}}'
SCRIPT_ARGS="--agent" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
  LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_CLUSTER_ID=onprem LAUNCHPAD_COMPUTE_TYPE=byo_k8s \
  FAKE_CURL_BODY="$AGENT_BODY" FAKE_KUBECTL_SERVER=https://10.0.0.5:6443
assert_exit_zero "agent mode succeeds against a private API server"
assert_eq "$(payload | json 'd["identity"]["connect_mode"]')" "agent" "callback says connect_mode agent"
assert_eq "$(payload | json 'd["credentials"]["token"]')" "None" "no ServiceAccount token in the callback"
assert_eq "$(payload | json 'd["identity"]["ca_data"]')" "" "no CA needed: Launchpad never dials the API server"
assert_not_contains "$(applied)" "kind: Secret
metadata:
  name: launchpad-deployer-token" "no long-lived ServiceAccount token Secret is created"
assert_contains "$(applied)" "kind: Role" "the Role is still applied"
assert_contains "$(applied)" "name: launchpad-agent-token" "agent token Secret applied"
assert_contains "$(applied)" "$(printf '%s' "$AGENT_TOKEN" | base64 | tr -d '\n')" "agent token goes into the Secret"
assert_contains "$(applied)" "kind: Deployment" "agent Deployment applied"
assert_contains "$(applied)" "serviceAccountName: launchpad-deployer" "agent runs as the launchpad-deployer ServiceAccount"
assert_contains "$(applied)" "image: registry.example/launchpad-k8s-agent:v1" "image from Launchpad's reply"
assert_contains "$(applied)" 'value: "https://launchpad.example/api"' "agent dials the Launchpad API the callback belongs to"
assert_contains "$(applied)" 'value: "cHVibGljLWtleQ=="' "public key from Launchpad's reply"
assert_contains "$(applied)" '"namespace_rules":[{"apiGroups":["apps"]' "allowlist in the ConfigMap is the Role's rules"
assert_contains "$(applied)" "readOnlyRootFilesystem: true" "agent container is locked down"
assert_not_contains "$(applied)" "LAUNCHPAD_AGENT_ALLOW_HTTP" "no plain-http switch for an https Launchpad"
# Every applied document must be valid YAML with the expected top-level keys (kubectl would refuse otherwise).
yaml_check="$(applied | python3 -c '
import sys
try:
    import yaml
except ImportError:
    print("skipped"); sys.exit(0)
docs = [d for d in yaml.safe_load_all(sys.stdin) if d]
bad = [d for d in docs if not isinstance(d, dict) or "kind" not in d or "metadata" not in d]
deploy = next((d for d in docs if d.get("kind") == "Deployment"), None)
labels = deploy["spec"]["template"]["metadata"]["labels"] if deploy else {}
print("ok" if not bad and deploy and labels.get("launchpad.dev/managed") == "true" and labels.get("app.kubernetes.io/name") == "launchpad-agent" else "bad: %r %r" % (bad, labels))
' 2>&1)"
case "$yaml_check" in ok|skipped) pass "applied manifests are valid YAML with pod labels in place ($yaml_check)" ;; *) fail "manifest YAML: $yaml_check" ;; esac
agent_owner_refs="$(applied | awk '/name: launchpad-agent/{f=1} f && /kind: ServiceAccount/{c++} END{print c+0}')"
[ "$agent_owner_refs" -ge 3 ] && pass "agent Secret, ConfigMap and Deployment are owned by the ServiceAccount" || fail "agent objects lack ownerReferences ($agent_owner_refs)"
assert_not_contains "$LAST_LOG" "$AGENT_TOKEN" "agent token never printed"
assert_not_contains "$(kubectl_calls)" "$AGENT_TOKEN" "agent token never in kubectl argv"
assert_contains "$LAST_LOG" "Connect mode:     agent" "summary names the mode"
assert_contains "$LAST_LOG" "agent is starting" "tells the user what happens next"
teardown

echo "# agent mode: a reply without agent material is refused, nothing else changes"
setup
SCRIPT_ARGS="--agent" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
  LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_CLUSTER_ID=onprem FAKE_CURL_BODY='{"status":"accepted"}'
assert_exit_nonzero "old Launchpad without agent support is refused"
assert_contains "$LAST_LOG" "sent no agent token" "says why"
assert_not_contains "$(applied)" "kind: Deployment" "no agent Deployment without a token"
teardown

echo "# agent mode: plain-http Launchpad only with an explicit LAUNCHPAD_AGENT_URL"
setup
SCRIPT_ARGS="--agent" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL=http://127.0.0.1:8080/api/infrastructures/onboarding/callback \
  LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_CLUSTER_ID=onprem FAKE_CURL_BODY="$AGENT_BODY"
assert_exit_nonzero "http callback without LAUNCHPAD_AGENT_URL is refused in agent mode"
teardown
setup
SCRIPT_ARGS="--agent" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL=http://127.0.0.1:8080/api/infrastructures/onboarding/callback \
  LAUNCHPAD_AGENT_URL=http://172.18.0.1:8080/api/v1 LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_CLUSTER_ID=onprem \
  LAUNCHPAD_AGENT_IMAGE=launchpad-k8s-agent:lane FAKE_CURL_BODY="$AGENT_BODY"
assert_exit_zero "explicit http agent URL is allowed for test setups"
assert_contains "$(applied)" 'value: "http://172.18.0.1:8080/api/v1"' "agent dials the explicit address"
assert_contains "$(applied)" "LAUNCHPAD_AGENT_ALLOW_HTTP" "plain-http switch set for the agent"
assert_contains "$(applied)" "image: launchpad-k8s-agent:lane" "LAUNCHPAD_AGENT_IMAGE overrides the reply"
assert_contains "$LAST_LOG" "WARNING" "warns loudly"
teardown

echo "# agent mode: dry run shows the agent manifests without a callback"
setup
SCRIPT_ARGS="--agent --dry-run" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" \
  LAUNCHPAD_ONBOARDING_TOKEN=tok123 LAUNCHPAD_CLUSTER_ID=onprem
assert_exit_zero "agent dry run succeeds"
assert_contains "$LAST_LOG" "kind: Deployment" "dry run prints the agent Deployment"
assert_contains "$LAST_LOG" "<public key from Launchpad>" "dry run shows placeholders for the reply"
assert_eq "$(payload)" "" "dry run makes no callback"
assert_eq "$(applied)" "" "dry run applies nothing"
teardown

echo "# bad connect mode"
setup
run_onboard LAUNCHPAD_CONNECT_MODE=telepathy
assert_exit_nonzero "unknown connect mode refused"
assert_eq "$(applied)" "" "nothing applied"
teardown


echo "# agent mode: refresh with LAUNCHPAD_ROTATE_AGENT_TOKEN=1 asks for and installs a new token"
setup
ROTATED_BODY='{"status":"recorded","event_id":"e1","agent":{"token":"lpa_rotated-token-never-printed_abcdef0123456789","public_key":"bmV3LWtleQ==","image":"registry.example/launchpad-k8s-agent:v1"}}'
SCRIPT_ARGS="--agent" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_API_KEY=lp_key_secret \
  LAUNCHPAD_CLUSTER_ID=onprem LAUNCHPAD_ROTATE_AGENT_TOKEN=1 FAKE_CURL_BODY="$ROTATED_BODY" FAKE_CURL_CODE=201
assert_exit_zero "rotation refresh succeeds"
assert_eq "$(payload | json 'd["rotate_agent_token"]')" "True" "refresh asks Launchpad to rotate"
assert_contains "$(applied)" "$(printf '%s' "lpa_rotated-token-never-printed_abcdef0123456789" | base64 | tr -d '\n')" "new token installed in the Secret"
assert_contains "$(applied)" 'value: "bmV3LWtleQ=="' "new public key installed"
assert_contains "$(applied)" "launchpad.dev/agent-token-fingerprint" "pod template carries the token fingerprint, so the agent restarts"
assert_not_contains "$LAST_LOG" "lpa_rotated" "rotated token never printed"
assert_contains "$LAST_LOG" "re-keyed" "says the agent was re-keyed"
teardown

echo "# agent mode: a plain refresh neither asks for nor installs a token"
setup
SCRIPT_ARGS="--agent" run_script LAUNCHPAD_INFRA_ID="$INFRA_ID" LAUNCHPAD_CALLBACK_URL="$CALLBACK_URL" LAUNCHPAD_API_KEY=lp_key_secret \
  LAUNCHPAD_CLUSTER_ID=onprem FAKE_CURL_CODE=201
assert_exit_zero "plain agent-mode refresh succeeds"
assert_eq "$(payload | json 'd["rotate_agent_token"]')" "False" "no rotation unless asked"
assert_not_contains "$(applied)" "kind: Deployment" "no agent Deployment re-applied on a plain refresh"
teardown

echo "# exposure: nodeport needs no ingress class and reports a node address; base domain rides on ingress"
setup
run_onboard LAUNCHPAD_EXPOSURE=nodeport FAKE_KUBECTL_INGRESS_CLASSES=""
assert_exit_zero "nodeport exposure works without any IngressClass"
assert_eq "$(payload | json 'd["identity"]["exposure"]')" "nodeport" "exposure reported"
assert_eq "$(payload | json 'd["identity"]["node_address"]')" "172.18.0.2" "first node address reported"
assert_eq "$(payload | json 'd["identity"]["ingress_class"]')" "none" "no ingress class needed"
teardown
setup
run_onboard LAUNCHPAD_EXPOSURE=nodeport LAUNCHPAD_NODE_ADDRESS=nodes.acme.example
assert_eq "$(payload | json 'd["identity"]["node_address"]')" "nodes.acme.example" "LAUNCHPAD_NODE_ADDRESS wins"
teardown
setup
run_onboard LAUNCHPAD_BASE_DOMAIN=apps.acme.example
assert_exit_zero "base domain with ingress"
assert_eq "$(payload | json 'd["identity"]["base_domain"]')" "apps.acme.example" "base domain reported"
assert_eq "$(payload | json 'd["identity"]["exposure"]')" "ingress" "default exposure is ingress"
teardown
setup
run_onboard LAUNCHPAD_EXPOSURE=loadbalancer LAUNCHPAD_BASE_DOMAIN=apps.acme.example
assert_exit_nonzero "a base domain needs ingress exposure"
assert_eq "$(applied)" "" "nothing applied"
teardown
setup
run_onboard LAUNCHPAD_EXPOSURE=sidedoor
assert_exit_nonzero "unknown exposure refused"
teardown

if [ "$FAILURES" -gt 0 ]; then
  echo "$FAILURES failure(s)"
  exit 1
fi
echo "all passed"
