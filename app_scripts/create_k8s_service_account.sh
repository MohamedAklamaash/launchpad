#!/bin/bash
set -euo pipefail

########################################
# USAGE
########################################

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: create_k8s_service_account.sh [--agent] [--dry-run] [--mock] [--discovery | --no-discovery]

Connects one Kubernetes cluster you run to Launchpad. Run it anywhere `kubectl` reaches the
cluster as someone who can create a namespace, a ServiceAccount, a Role and a RoleBinding.

Two ways Launchpad can reach the cluster:
  direct (default)  Launchpad dials your API server over HTTPS. It must be reachable from the
                    internet (or from wherever Launchpad runs) and its certificate must be valid
                    for the address you give. The ServiceAccount token is sent to Launchpad once,
                    over HTTPS, and stored encrypted.
  --agent           Nothing dials in. The script installs one small Deployment (launchpad-agent)
                    in the Launchpad namespace, running as the same ServiceAccount. It connects
                    OUT to Launchpad over HTTPS and runs signed commands against the in-cluster
                    API server. No token leaves the cluster, no port opens. Use this for a
                    private or on-prem cluster.

Safe to run repeatedly. Every run converges the cluster to the current Launchpad policy:
  - creates one new namespace for your Launchpad apps (default: launchpad); it refuses a
    namespace it did not create, because a Deployment can mount any Secret and run as any
    ServiceAccount in its own namespace
  - creates the launchpad-deployer ServiceAccount in it, with a Role that covers that one
    namespace only (no ClusterRole, no API access to Secrets, no other namespace)
  - creates a token for that ServiceAccount, and, if you name a registry, the pull secret your
    apps' images are pulled with
  - reports the API server address, its CA and the token to Launchpad (onboarding token), or
    the applied policy version (script API key, for a refresh)

The token is sent only in the body of the HTTPS request to Launchpad, which stores it
encrypted. It is never printed and never passed on a command line.

Options:
  --agent     Agent mode (see above). Same as LAUNCHPAD_CONNECT_MODE=agent.
  --dry-run   Show the manifests without applying them. No callback.
  --discovery
              Also let Launchpad see the rest of the cluster, read only: a launchpad-discovery
              ClusterRole (get and list on nodes, namespaces, workloads, services, ingresses,
              volumes and storage classes; no Secrets, no ConfigMaps, no exec or logs) bound to
              the same ServiceAccount. The dashboard then lists what already runs in your cluster.
              Without it Launchpad sees only its own namespace. A later run keeps whatever you
              chose; --no-discovery removes the ClusterRole again.
  --mock      Demo mode: no kubectl calls at all; reports a simulated cluster. Only a demo
              Launchpad accepts it; production refuses mock runs.

Environment variables (the dashboard's command sets the first five for you):
  LAUNCHPAD_INFRA_ID              Infrastructure id. Required for the callback.
  LAUNCHPAD_CALLBACK_URL          Launchpad callback URL. Required for the callback.
  LAUNCHPAD_ONBOARDING_TOKEN      Single-use token for the first connection.
  LAUNCHPAD_API_KEY               Script API key, for a policy refresh after the first connection.
  LAUNCHPAD_CLUSTER_ID            The cluster name the infrastructure was created with.
  LAUNCHPAD_COMPUTE_TYPE          "byo_k8s" (the only value).
  LAUNCHPAD_K8S_CONTEXT           kubectl context to use. Default: the current context.
  LAUNCHPAD_NAMESPACE             Namespace for your apps. Default: launchpad.
  LAUNCHPAD_API_SERVER            https:// address Launchpad should use for the API server, if it
                                  differs from the one in your kubeconfig (for example a public
                                  load balancer in front of a private endpoint). Direct mode only.
  LAUNCHPAD_CONNECT_MODE          "direct" (default) or "agent".
  LAUNCHPAD_AGENT_IMAGE           Agent mode: the agent image to run, if you mirror it into your own
                                  registry (default: the image Launchpad names in its reply).
  LAUNCHPAD_ROTATE_AGENT_TOKEN=1  Agent mode, with LAUNCHPAD_API_KEY: ask Launchpad for a new agent
                                  token and key, install them and restart the agent. The old token
                                  stops working at once.
  LAUNCHPAD_AGENT_URL             Agent mode: the Launchpad API address the agent dials
                                  (default: derived from the callback URL, https://<launchpad>/api).
  LAUNCHPAD_EXPOSURE              How apps are reached: "ingress" (default; your ingress controller),
                                  "nodeport" (a NodePort Service per app; the URL uses a node address)
                                  or "loadbalancer" (a LoadBalancer Service per app, e.g. MetalLB).
  LAUNCHPAD_BASE_DOMAIN           Ingress only: a domain whose wildcard points at your ingress
                                  controller; each app also answers at <app>.<domain>.
  LAUNCHPAD_NODE_ADDRESS          NodePort only: the node address in app URLs. Default: the first
                                  node's external, else internal, address.
  LAUNCHPAD_INGRESS_CLASS         IngressClass for your apps. Default: the cluster's default class.
  LAUNCHPAD_INGRESS_NAMESPACE     Namespace your ingress controller runs in. Set it if your CNI
                                  enforces NetworkPolicy, so app pods admit traffic from it.
  LAUNCHPAD_REGISTRY              Registry path your images are pushed to and pulled from,
                                  e.g. ghcr.io/acme/launchpad. Needed before your first deploy.
  LAUNCHPAD_REGISTRY_INSECURE=1   The registry speaks plain HTTP (an in-cluster or lab registry your
                                  nodes already trust). In-cluster builds then push without TLS.
  LAUNCHPAD_REGISTRY_USERNAME     Registry user with push and pull access.
  LAUNCHPAD_REGISTRY_PASSWORD     Its password or access token (stored encrypted by Launchpad). If it is
                                  not set, the script asks for it on the terminal without echoing it.
  LAUNCHPAD_DISCOVERY=1 / 0       Same as --discovery / --no-discovery.
  LAUNCHPAD_DRY_RUN=1             Same as --dry-run.
  LAUNCHPAD_MOCK=1                Same as --mock.

To undo: delete_k8s_service_account.sh (same directory) removes everything Launchpad deployed,
retained volumes after asking, and Launchpad's access, then checks nothing is left (--verify is
read-only; --keep-apps removes only the access). By hand, removing only the access:
    kubectl -n NAMESPACE delete serviceaccount launchpad-deployer
  It owns the Role, RoleBinding, token and pull secret, so they go with it and the token stops working.
  If you ran --discovery, also remove the cluster-wide read access (it is cluster-scoped, so the
  ServiceAccount cannot own it):
    kubectl delete clusterrolebinding,clusterrole launchpad-discovery
  Remove everything Launchpad deployed as well:
    kubectl delete namespace NAMESPACE
  Deleting the token Secret revokes the token immediately. In agent mode, deleting the
  ServiceAccount (or the launchpad-agent-token Secret) stops the agent for good.
USAGE
  exit 0
fi

# BEGIN GENERATED: byo-policy — source: deployment-services/infrastructure-service/api/cloud_providers/byo/policy.json
POLICY_VERSION=4
DEFAULT_NAMESPACE="launchpad"
SERVICE_ACCOUNT="launchpad-deployer"
ROLE_NAME="launchpad-deployer"
TOKEN_SECRET="launchpad-deployer-token"
PULL_SECRET="launchpad-registry"
CLUSTER_ROLE="launchpad-discovery"
ROLE_RULES=$(cat <<'RULES'
- apiGroups: ["apps"]
  resources: ["deployments"]
  verbs: ["create", "delete", "get", "list", "patch"]
- apiGroups: [""]
  resources: ["configmaps", "services"]
  verbs: ["create", "delete", "get", "list", "patch"]
- apiGroups: ["networking.k8s.io"]
  resources: ["ingresses"]
  verbs: ["create", "delete", "get", "list", "patch"]
- apiGroups: ["networking.k8s.io"]
  resources: ["networkpolicies"]
  verbs: ["create", "delete", "get", "list"]
- apiGroups: [""]
  resources: ["events", "pods"]
  verbs: ["get", "list"]
- apiGroups: [""]
  resources: ["pods/log"]
  verbs: ["get"]
- apiGroups: [""]
  resources: ["persistentvolumeclaims"]
  verbs: ["delete", "get", "list"]
- apiGroups: ["apps"]
  resources: ["daemonsets", "statefulsets"]
  verbs: ["delete", "get", "list"]
- apiGroups: ["autoscaling"]
  resources: ["horizontalpodautoscalers"]
  verbs: ["delete", "get", "list"]
- apiGroups: ["batch"]
  resources: ["cronjobs", "jobs"]
  verbs: ["create", "delete", "get", "list"]
- apiGroups: [""]
  resources: ["serviceaccounts"]
  verbs: ["delete"]
  resourceNames: ["launchpad-deployer"]
- apiGroups: ["metrics.k8s.io"]
  resources: ["pods"]
  verbs: ["get", "list"]
RULES
)
DISCOVERY_RULES=$(cat <<'RULES'
- apiGroups: [""]
  resources: ["nodes"]
  verbs: ["get", "list"]
- apiGroups: [""]
  resources: ["namespaces"]
  verbs: ["get", "list"]
- apiGroups: ["apps"]
  resources: ["daemonsets", "deployments", "statefulsets"]
  verbs: ["get", "list"]
- apiGroups: [""]
  resources: ["services"]
  verbs: ["get", "list"]
- apiGroups: ["networking.k8s.io"]
  resources: ["ingressclasses", "ingresses"]
  verbs: ["get", "list"]
- apiGroups: [""]
  resources: ["persistentvolumeclaims", "persistentvolumes"]
  verbs: ["get", "list"]
- apiGroups: ["storage.k8s.io"]
  resources: ["storageclasses"]
  verbs: ["get", "list"]
RULES
)
ROLE_RULES_JSON=$(cat <<'RULES_JSON'
[{"apiGroups":["apps"],"resources":["deployments"],"verbs":["create","delete","get","list","patch"]},{"apiGroups":[""],"resources":["configmaps","services"],"verbs":["create","delete","get","list","patch"]},{"apiGroups":["networking.k8s.io"],"resources":["ingresses"],"verbs":["create","delete","get","list","patch"]},{"apiGroups":["networking.k8s.io"],"resources":["networkpolicies"],"verbs":["create","delete","get","list"]},{"apiGroups":[""],"resources":["events","pods"],"verbs":["get","list"]},{"apiGroups":[""],"resources":["pods/log"],"verbs":["get"]},{"apiGroups":[""],"resources":["persistentvolumeclaims"],"verbs":["delete","get","list"]},{"apiGroups":["apps"],"resources":["daemonsets","statefulsets"],"verbs":["delete","get","list"]},{"apiGroups":["autoscaling"],"resources":["horizontalpodautoscalers"],"verbs":["delete","get","list"]},{"apiGroups":["batch"],"resources":["cronjobs","jobs"],"verbs":["create","delete","get","list"]},{"apiGroups":[""],"resources":["serviceaccounts"],"verbs":["delete"],"resourceNames":["launchpad-deployer"]},{"apiGroups":["metrics.k8s.io"],"resources":["pods"],"verbs":["get","list"]}]
RULES_JSON
)
DISCOVERY_RULES_JSON=$(cat <<'RULES_JSON'
[{"apiGroups":[""],"resources":["nodes"],"verbs":["get","list"]},{"apiGroups":[""],"resources":["namespaces"],"verbs":["get","list"]},{"apiGroups":["apps"],"resources":["daemonsets","deployments","statefulsets"],"verbs":["get","list"]},{"apiGroups":[""],"resources":["services"],"verbs":["get","list"]},{"apiGroups":["networking.k8s.io"],"resources":["ingressclasses","ingresses"],"verbs":["get","list"]},{"apiGroups":[""],"resources":["persistentvolumeclaims","persistentvolumes"],"verbs":["get","list"]},{"apiGroups":["storage.k8s.io"],"resources":["storageclasses"],"verbs":["get","list"]}]
RULES_JSON
)
# END GENERATED

# The whole script lives in main, called on the last line, so a download cut off mid-stream
# (`curl | bash`) fails to parse and runs nothing.
main() {

DRY_RUN="${LAUNCHPAD_DRY_RUN:-0}"
MOCK_MODE="${LAUNCHPAD_MOCK:-0}"
# on: create or converge the ClusterRole; off: remove it; keep: leave the cluster as it is
# (converging a ClusterRole an earlier --discovery run created).
case "${LAUNCHPAD_DISCOVERY:-}" in
  1|on|true) DISCOVERY=on ;;
  0|off|false) DISCOVERY=off ;;
  "") DISCOVERY=keep ;;
  *) _fail "LAUNCHPAD_DISCOVERY must be 1 or 0 (got '$LAUNCHPAD_DISCOVERY')." ;;
esac
CONNECT_MODE="${LAUNCHPAD_CONNECT_MODE:-direct}"
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --mock) MOCK_MODE=1 ;;
    --discovery) DISCOVERY=on ;;
    --no-discovery) DISCOVERY=off ;;
    --agent) CONNECT_MODE=agent ;;
    *) _fail "Unknown option: $arg (try --help)" ;;
  esac
done
case "$CONNECT_MODE" in
  direct|agent) ;;
  *) _fail "LAUNCHPAD_CONNECT_MODE must be direct or agent (got '$CONNECT_MODE')." ;;
esac
AGENT_NAME="launchpad-agent"
AGENT_TOKEN_SECRET="launchpad-agent-token"
AGENT_URL=""
AGENT_ALLOW_HTTP=0

COMPUTE_TYPE="${LAUNCHPAD_COMPUTE_TYPE:-byo_k8s}"
[ "$COMPUTE_TYPE" = "byo_k8s" ] || _fail "LAUNCHPAD_COMPUTE_TYPE must be byo_k8s (got '$COMPUTE_TYPE')."
NAMESPACE="${LAUNCHPAD_NAMESPACE:-$DEFAULT_NAMESPACE}"
_dns_label "$NAMESPACE" || _fail "LAUNCHPAD_NAMESPACE must be a DNS label: lowercase letters, digits and '-', at most 63 (got '$NAMESPACE')."
case "$NAMESPACE" in
  kube-*|default) _fail "LAUNCHPAD_NAMESPACE must be a namespace of its own, not '$NAMESPACE'." ;;
esac
CLUSTER_ID="${LAUNCHPAD_CLUSTER_ID:-}"
EXPOSURE="${LAUNCHPAD_EXPOSURE:-ingress}"
case "$EXPOSURE" in
  ingress|nodeport|loadbalancer) ;;
  *) _fail "LAUNCHPAD_EXPOSURE must be ingress, nodeport or loadbalancer (got '$EXPOSURE')." ;;
esac
BASE_DOMAIN="${LAUNCHPAD_BASE_DOMAIN:-}"
[ -z "$BASE_DOMAIN" ] || _dns_subdomain "$BASE_DOMAIN" || _fail "LAUNCHPAD_BASE_DOMAIN must be a DNS name (got '$BASE_DOMAIN')."
[ -z "$BASE_DOMAIN" ] || [ "$EXPOSURE" = ingress ] || _fail "LAUNCHPAD_BASE_DOMAIN needs LAUNCHPAD_EXPOSURE=ingress (hosts are routed by your ingress controller)."
NODE_ADDRESS="${LAUNCHPAD_NODE_ADDRESS:-}"
[ -z "${LAUNCHPAD_INFRA_ID:-}" ] || [[ "$LAUNCHPAD_INFRA_ID" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] \
  || _fail "LAUNCHPAD_INFRA_ID must be the infrastructure id from the dashboard (got '$LAUNCHPAD_INFRA_ID')."
INGRESS_NAMESPACE="${LAUNCHPAD_INGRESS_NAMESPACE:-}"
[ -z "$INGRESS_NAMESPACE" ] || _dns_label "$INGRESS_NAMESPACE" \
  || _fail "LAUNCHPAD_INGRESS_NAMESPACE must be a DNS label (got '$INGRESS_NAMESPACE')."
REGISTRY="${LAUNCHPAD_REGISTRY:-}"
REGISTRY_INSECURE=false
case "${LAUNCHPAD_REGISTRY_INSECURE:-0}" in
  1|true|yes) REGISTRY_INSECURE=true ;;
  0|false|no|"") ;;
  *) _fail "LAUNCHPAD_REGISTRY_INSECURE must be 1 or 0 (got '$LAUNCHPAD_REGISTRY_INSECURE')." ;;
esac
if [ -n "$REGISTRY" ]; then
  [[ "$REGISTRY" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]+)?(/[a-z0-9._-]+)+$ ]] \
    || _fail "LAUNCHPAD_REGISTRY must look like registry.example.com/org/path (got '$REGISTRY')."
  [ -n "${LAUNCHPAD_REGISTRY_USERNAME:-}" ] \
    || _fail "LAUNCHPAD_REGISTRY needs LAUNCHPAD_REGISTRY_USERNAME and a password (push and pull access)."
  if [ -z "${LAUNCHPAD_REGISTRY_PASSWORD:-}" ] && [ "$MOCK_MODE" != "1" ] && { exec 3</dev/tty; } 2>/dev/null; then
    printf 'Password or token for %s on %s (not shown): ' "$LAUNCHPAD_REGISTRY_USERNAME" "${REGISTRY%%/*}" > /dev/tty
    IFS= read -rs LAUNCHPAD_REGISTRY_PASSWORD <&3 || true
    exec 3<&-
    echo > /dev/tty
  fi
  [ -n "${LAUNCHPAD_REGISTRY_PASSWORD:-}" ] \
    || _fail "LAUNCHPAD_REGISTRY needs LAUNCHPAD_REGISTRY_USERNAME and a password: set LAUNCHPAD_REGISTRY_PASSWORD or run the command in an interactive terminal."
fi

_callback_url_ok() {
  local url="$1" rest authority host port=""
  case "$url" in https://?*) return 0 ;; esac
  rest="${url#http://}"
  [ "$rest" != "$url" ] || return 1
  authority="${rest%%/*}"
  host="${authority%%:*}"
  [ "$host" = "$authority" ] || port="${authority#*:}"
  case "$host" in localhost|127.0.0.1) ;; *) return 1 ;; esac
  [ -z "$port" ] || [[ "$port" =~ ^[0-9]+$ ]]
}

CALLBACK_CONFIGURED=0
if [ -n "${LAUNCHPAD_INFRA_ID:-}${LAUNCHPAD_CALLBACK_URL:-}${LAUNCHPAD_ONBOARDING_TOKEN:-}${LAUNCHPAD_API_KEY:-}" ]; then
  CALLBACK_CONFIGURED=1
  [ -n "${LAUNCHPAD_INFRA_ID:-}" ] || _fail "LAUNCHPAD_INFRA_ID is missing. Copy the full command from the dashboard again."
  [ -n "${LAUNCHPAD_CALLBACK_URL:-}" ] || _fail "LAUNCHPAD_CALLBACK_URL is missing. Copy the full command from the dashboard again."
  [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}${LAUNCHPAD_API_KEY:-}" ] \
    || _fail "Neither LAUNCHPAD_ONBOARDING_TOKEN nor LAUNCHPAD_API_KEY is set. Copy the full command from the dashboard again."
  [ -n "$CLUSTER_ID" ] || _fail "LAUNCHPAD_CLUSTER_ID is missing. Copy the full command from the dashboard again."
  _callback_url_ok "$LAUNCHPAD_CALLBACK_URL" \
    || _fail "LAUNCHPAD_CALLBACK_URL must be https, or http://localhost / http://127.0.0.1 (got '$LAUNCHPAD_CALLBACK_URL')."
  command -v curl >/dev/null 2>&1 || _fail "curl is required to report back to Launchpad."
fi
if [ "$CONNECT_MODE" = "agent" ]; then
  # The agent dials the Launchpad API the callback URL belongs to (https://<launchpad>/api). A
  # plain-http address is a test setup (the kind lane's stand-in Launchpad) and must be named
  # explicitly with LAUNCHPAD_AGENT_URL.
  AGENT_URL="${LAUNCHPAD_AGENT_URL:-}"
  if [ -z "$AGENT_URL" ] && [ -n "${LAUNCHPAD_CALLBACK_URL:-}" ]; then
    AGENT_URL="$(printf '%s' "$LAUNCHPAD_CALLBACK_URL" | sed -E 's#/infrastructures/onboarding/callback/?$##')"
    [ "$AGENT_URL" != "$LAUNCHPAD_CALLBACK_URL" ] || _fail "LAUNCHPAD_CALLBACK_URL does not look like Launchpad's onboarding callback; set LAUNCHPAD_AGENT_URL to the Launchpad API address."
  fi
  case "$AGENT_URL" in
    https://?*) ;;
    http://?*)
      [ -n "${LAUNCHPAD_AGENT_URL:-}" ] || _fail "The agent needs an https:// Launchpad address; the callback URL is plain http. Set LAUNCHPAD_AGENT_URL explicitly for a test setup."
      AGENT_ALLOW_HTTP=1
      echo "WARNING: LAUNCHPAD_AGENT_URL is plain http; the agent will not verify TLS. Test setups only." >&2 ;;
    "") [ "$CALLBACK_CONFIGURED" = "1" ] && _fail "Agent mode needs LAUNCHPAD_CALLBACK_URL (or LAUNCHPAD_AGENT_URL)." ;;
    *) _fail "LAUNCHPAD_AGENT_URL must be an https:// address (got '$AGENT_URL')." ;;
  esac
  [ -z "${LAUNCHPAD_API_SERVER:-}" ] || echo "NOTE: LAUNCHPAD_API_SERVER is ignored in agent mode; the agent uses the in-cluster API server." >&2
fi

KUBECTL=(kubectl)
[ -z "${LAUNCHPAD_K8S_CONTEXT:-}" ] || KUBECTL+=(--context "$LAUNCHPAD_K8S_CONTEXT")

DISCOVERY_EXISTS=0
if [ "$MOCK_MODE" = "1" ]; then
  CONTEXT="mock"
  SERVER="https://${CLUSTER_ID:-cluster}.k8s.mock.invalid"
  CLUSTER_UID="00000000-0000-0000-0000-000000000000"
  INGRESS_CLASS="${LAUNCHPAD_INGRESS_CLASS:-nginx}"
  [ "$EXPOSURE" = ingress ] || INGRESS_CLASS="${LAUNCHPAD_INGRESS_CLASS:-none}"
  [ "$EXPOSURE" != nodeport ] || NODE_ADDRESS="${NODE_ADDRESS:-203.0.113.10}"
  CALLER="mock"
  [ "$DISCOVERY" = on ] || DISCOVERY=off
else
  command -v kubectl >/dev/null 2>&1 || _fail "kubectl is not installed or not on PATH."
  CONTEXT="${LAUNCHPAD_K8S_CONTEXT:-$(kubectl config current-context 2>/dev/null || true)}"
  [ -n "$CONTEXT" ] || _fail "kubectl has no current context. Run: kubectl config use-context YOUR_CLUSTER (or set LAUNCHPAD_K8S_CONTEXT)."
  CALLER="kubectl-context:$CONTEXT"
  CLUSTER_UID="$("${KUBECTL[@]}" get namespace kube-system -o jsonpath='{.metadata.uid}' 2>/dev/null || true)"
  [ -n "$CLUSTER_UID" ] || _fail "Cannot reach the cluster of context '$CONTEXT' (kubectl get namespace kube-system failed). Check the context and your credentials."
  for check in "create namespaces" "create roles -n $NAMESPACE" "create rolebindings -n $NAMESPACE" "create serviceaccounts -n $NAMESPACE" "create secrets -n $NAMESPACE"; do
    # shellcheck disable=SC2086
    [ "$("${KUBECTL[@]}" auth can-i $check 2>/dev/null || true)" = "yes" ] \
      || _fail "Your kubectl user cannot '$check' in context '$CONTEXT'. Nothing was changed. Run this as a cluster admin."
  done
  if "${KUBECTL[@]}" get namespace "$NAMESPACE" -o name >/dev/null 2>&1 \
      && [ "$("${KUBECTL[@]}" get namespace "$NAMESPACE" -o jsonpath='{.metadata.labels.app\.kubernetes\.io/managed-by}' 2>/dev/null || true)" != launchpad ]; then
    _fail "Namespace '$NAMESPACE' already exists and this script did not create it. Launchpad's Role can create Deployments in its namespace, and a Deployment can mount any Secret or run as any ServiceAccount there, so Launchpad needs a namespace of its own. Set LAUNCHPAD_NAMESPACE to a new name. Nothing was changed."
  fi
  _detect_discovery
  SERVER="${LAUNCHPAD_API_SERVER:-$("${KUBECTL[@]}" config view --minify --raw -o jsonpath='{.clusters[0].cluster.server}' 2>/dev/null || true)}"
  if [ "$EXPOSURE" = ingress ]; then
    INGRESS_CLASS="${LAUNCHPAD_INGRESS_CLASS:-$(_default_ingress_class)}"
    [ -n "$INGRESS_CLASS" ] || _fail "No default IngressClass found. Install an ingress controller and set LAUNCHPAD_INGRESS_CLASS, or expose apps without one: LAUNCHPAD_EXPOSURE=nodeport (or loadbalancer)."
    [ -n "$INGRESS_NAMESPACE" ] || INGRESS_NAMESPACE="$(_ingress_controller_namespace)"
  else
    INGRESS_CLASS="${LAUNCHPAD_INGRESS_CLASS:-none}"
  fi
  if [ "$EXPOSURE" = nodeport ] && [ -z "$NODE_ADDRESS" ]; then
    NODE_ADDRESS="$("${KUBECTL[@]}" get nodes -o jsonpath='{range .items[*]}{range .status.addresses[?(@.type=="ExternalIP")]}{.address}{"\n"}{end}{end}' 2>/dev/null | head -1 || true)"
    [ -n "$NODE_ADDRESS" ] || NODE_ADDRESS="$("${KUBECTL[@]}" get nodes -o jsonpath='{range .items[*]}{range .status.addresses[?(@.type=="InternalIP")]}{.address}{"\n"}{end}{end}' 2>/dev/null | head -1 || true)"
    [ -n "$NODE_ADDRESS" ] || _fail "LAUNCHPAD_EXPOSURE=nodeport needs a node address for app URLs and none was found: set LAUNCHPAD_NODE_ADDRESS."
  fi
fi
case "$SERVER" in
  https://?*) ;;
  *) _fail "The API server address must be https:// (got '$SERVER'). Set LAUNCHPAD_API_SERVER to the address Launchpad should use." ;;
esac
_dns_subdomain "$INGRESS_CLASS" || _fail "LAUNCHPAD_INGRESS_CLASS must be an IngressClass name (got '$INGRESS_CLASS')."

echo "Launchpad: connect Kubernetes cluster"
echo "  Context:          $CONTEXT"
echo "  Connect mode:     $CONNECT_MODE"
if [ "$CONNECT_MODE" = "agent" ]; then
  echo "  Agent dials:      ${AGENT_URL:-(not set)}"
else
  echo "  API server:       $SERVER"
fi
echo "  Namespace:        $NAMESPACE"
echo "  ServiceAccount:   $SERVICE_ACCOUNT"
echo "  Exposure:         $EXPOSURE${BASE_DOMAIN:+ (apps at <app>.$BASE_DOMAIN)}${NODE_ADDRESS:+ (node $NODE_ADDRESS)}"
echo "  Ingress class:    $INGRESS_CLASS"
echo "  Ingress traffic:  ${INGRESS_NAMESPACE:-not detected (set LAUNCHPAD_INGRESS_NAMESPACE if your CNI enforces NetworkPolicy)}"
echo "  Registry:         ${REGISTRY:-none yet (set LAUNCHPAD_REGISTRY before your first deploy)}${REGISTRY:+$([ "$REGISTRY_INSECURE" = true ] && echo ' (plain HTTP)')}"
echo "  Policy version:   $POLICY_VERSION"
[ "$MOCK_MODE" = "1" ] || echo "  In-cluster builds: $(_build_nodes_note)"
case "$DISCOVERY" in
  on) echo "  Discovery:        cluster-wide, read only (ClusterRole $CLUSTER_ROLE)" ;;
  *) echo "  Discovery:        this namespace only (add --discovery to let the dashboard list the whole cluster)" ;;
esac
[ "$MOCK_MODE" = "1" ] && echo "  Mode:             MOCK (demo; no kubectl calls)"
[ "$DRY_RUN" = "1" ] && echo "  Mode:             DRY RUN (no changes, no callback)"
echo ""

WORK_DIR="$(umask 077; mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

TOKEN=""
CA_DATA=""
if [ "$MOCK_MODE" != "1" ]; then
  _step "Namespace and ServiceAccount"
  _identity_manifests > "$WORK_DIR/identity.yaml"
  _apply "$WORK_DIR/identity.yaml"
  _read_service_account_uid
  if [ "$CONNECT_MODE" = "agent" ]; then
    _step "Role and RoleBinding, owned by the ServiceAccount (no token leaves the cluster)"
  else
    _step "Role, RoleBinding and token, owned by the ServiceAccount"
  fi
  _access_manifests > "$WORK_DIR/access.yaml"
  _apply "$WORK_DIR/access.yaml"
  if [ "$DISCOVERY" = on ]; then
    _step "Cluster-wide read-only access: ClusterRole and ClusterRoleBinding $CLUSTER_ROLE"
    _discovery_manifests > "$WORK_DIR/discovery.yaml"
    _apply "$WORK_DIR/discovery.yaml"
  elif [ "$DISCOVERY_EXISTS" = 1 ]; then
    _step "Removing cluster-wide read access (ClusterRole and ClusterRoleBinding $CLUSTER_ROLE)"
    if [ "$DRY_RUN" = "1" ]; then
      echo "    would run: kubectl delete clusterrolebinding,clusterrole $CLUSTER_ROLE"
    else
      "${KUBECTL[@]}" delete clusterrolebinding,clusterrole "$CLUSTER_ROLE" --ignore-not-found 2>&1 | sed 's/^/    /'
    fi
  fi
  if [ -n "$REGISTRY" ]; then
    _step "Registry pull secret $PULL_SECRET"
    _pull_secret_manifest > "$WORK_DIR/pull-secret.yaml"
    _apply "$WORK_DIR/pull-secret.yaml" "(Secret $PULL_SECRET, contents hidden)"
  fi
  if [ "$DRY_RUN" != "1" ] && [ "$CONNECT_MODE" != "agent" ]; then
    _step "Token for $SERVICE_ACCOUNT"
    _read_token
  fi
  if [ "$DRY_RUN" = "1" ] && [ "$CONNECT_MODE" = "agent" ]; then
    _step "Agent Deployment $AGENT_NAME (token and image come from Launchpad's reply)"
    AGENT_TOKEN="<agent token from Launchpad>" AGENT_PUBLIC_KEY="<public key from Launchpad>" \
      AGENT_IMAGE="${LAUNCHPAD_AGENT_IMAGE:-<image from Launchpad>}" _agent_manifests > "$WORK_DIR/agent.yaml"
    _apply "$WORK_DIR/agent.yaml"
  fi
fi

if [ "$DRY_RUN" = "1" ]; then
  echo ""
  echo "Dry run finished. Nothing was changed and Launchpad was not contacted."
  exit 0
fi
if [ "$CALLBACK_CONFIGURED" != "1" ]; then
  _print_done
  echo "LAUNCHPAD_INFRA_ID and LAUNCHPAD_CALLBACK_URL are not set, so Launchpad was not told."
  echo "Run the command from the dashboard to finish connecting."
  exit 0
fi
_post_callback
}

########################################
# HELPERS
########################################

_fail() {
  echo "" >&2
  echo "ERROR: $*" >&2
  echo "Launchpad setup did not finish. Nothing after this point was changed." >&2
  exit 1
}

_step() {
  echo "==> $*"
}

_dns_label() {
  [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]]
}

_dns_subdomain() {
  [[ "$1" =~ ^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$ ]]
}

_default_ingress_class() {
  local classes default
  classes="$("${KUBECTL[@]}" get ingressclass -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.metadata.annotations.ingressclass\.kubernetes\.io/is-default-class}{"\n"}{end}' 2>/dev/null || true)"
  default="$(awk '$2 == "true" { print $1; exit }' <<<"$classes")"
  if [ -z "$default" ] && [ "$(grep -c . <<<"$classes" || true)" = "1" ]; then
    default="$(awk '{ print $1 }' <<<"$classes")"
  fi
  printf '%s' "$default"
}

# Where the ingress controller runs: first by the pods' well-known label (anywhere in the
# cluster: k3s installs Traefik in kube-system, Helm installs land wherever the customer chose),
# then by the chart's usual namespace, by IngressClass .spec.controller. App pods get a
# default-deny NetworkPolicy that admits this namespace on the serving port.
_ingress_controller_namespace() {
  local controller selector namespace found
  controller="$("${KUBECTL[@]}" get ingressclass "$INGRESS_CLASS" -o jsonpath='{.spec.controller}' 2>/dev/null || true)"
  case "$controller" in
    k8s.io/ingress-nginx) selector=app.kubernetes.io/name=ingress-nginx; namespace=ingress-nginx ;;
    traefik.io/ingress-controller) selector=app.kubernetes.io/name=traefik; namespace=traefik ;;
    webapprouting.kubernetes.azure.com/nginx) selector=app.kubernetes.io/name=nginx; namespace=app-routing-system ;;
    haproxy.org/ingress-controller/haproxy) selector=app.kubernetes.io/name=kubernetes-ingress; namespace=haproxy-controller ;;
    projectcontour.io/contour) selector=app.kubernetes.io/name=contour; namespace=projectcontour ;;
    *) return 0 ;;
  esac
  found="$("${KUBECTL[@]}" get pods --all-namespaces -l "$selector" -o jsonpath='{range .items[*]}{.metadata.namespace}{"\n"}{end}' 2>/dev/null | head -1 || true)"
  if [ -n "$found" ] && _dns_label "$found"; then
    printf '%s' "$found"
    return 0
  fi
  "${KUBECTL[@]}" get namespace "$namespace" >/dev/null 2>&1 && printf '%s' "$namespace"
  return 0
}

# AppArmor hosts (Ubuntu, Debian, SUSE images: AKS default pools, GKE Ubuntu images, k3s on Ubuntu)
# apply containerd's default profile to every container, which denies the mount-propagation change
# rootless BuildKit needs, and the baseline Pod Security level forbids Unconfined; in-cluster builds
# do not run there yet (docs/ONBOARDING_KUBERNETES.md, Builds). Say so now, not at the first build.
_build_nodes_note() {
  local images apparmor total
  images="$("${KUBECTL[@]}" get nodes -o jsonpath='{range .items[*]}{.status.nodeInfo.osImage}{"\n"}{end}' 2>/dev/null || true)"
  total="$(grep -c . <<<"$images" || true)"
  apparmor="$(grep -c -i -E 'ubuntu|debian|suse' <<<"$images" || true)"
  if [ "${total:-0}" = 0 ]; then
    printf 'node OS not readable; AppArmor nodes (Ubuntu, Debian, SUSE) cannot run in-cluster builds yet'
  elif [ "${apparmor:-0}" = 0 ]; then
    printf 'no AppArmor node image seen (Ubuntu, Debian and SUSE images would block them)'
  else
    printf 'NOT AVAILABLE on %s of %s nodes: AppArmor node image (%s). Deploys work; images must be built elsewhere or on a pool without AppArmor (Amazon Linux, Flatcar, Bottlerocket). See the Builds section of the Kubernetes guide.' \
      "$apparmor" "$total" "$(grep -i -E 'ubuntu|debian|suse' <<<"$images" | head -1)"
  fi
}

# Every object carries the teardown labels, so delete_k8s_service_account.sh and
# verify_k8s_cleanup.sh find all of them even without Launchpad.
_labels() {
  echo "    app.kubernetes.io/managed-by: launchpad"
  echo "    launchpad.dev/managed: \"true\""
  [ -z "${LAUNCHPAD_INFRA_ID:-}" ] || echo "    launchpad.dev/infra: \"$LAUNCHPAD_INFRA_ID\""
}

# The Role, RoleBinding and both Secrets are owned by the ServiceAccount: deleting it (the one
# RBAC delete Launchpad's Role allows) garbage-collects all of Launchpad's access at once.
_owned_by_service_account() {
  cat <<YAML
  ownerReferences:
    - apiVersion: v1
      kind: ServiceAccount
      name: $SERVICE_ACCOUNT
      uid: $SA_UID
YAML
}

_identity_manifests() {
  cat <<YAML
apiVersion: v1
kind: Namespace
metadata:
  name: $NAMESPACE
  labels:
$(_labels)
    pod-security.kubernetes.io/enforce: baseline
---
apiVersion: v1
kind: ServiceAccount
metadata:
  name: $SERVICE_ACCOUNT
  namespace: $NAMESPACE
  labels:
$(_labels)
automountServiceAccountToken: false
YAML
}

_access_manifests() {
  cat <<YAML
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: $ROLE_NAME
  namespace: $NAMESPACE
  labels:
$(_labels)
    launchpad.dev/policy-version: "$POLICY_VERSION"
$(_owned_by_service_account)
rules:
$ROLE_RULES
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: $ROLE_NAME
  namespace: $NAMESPACE
  labels:
$(_labels)
$(_owned_by_service_account)
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: $ROLE_NAME
subjects:
  - kind: ServiceAccount
    name: $SERVICE_ACCOUNT
    namespace: $NAMESPACE
YAML
  [ "$CONNECT_MODE" = "agent" ] || _token_secret_manifest
}

_token_secret_manifest() {
  cat <<YAML
---
apiVersion: v1
kind: Secret
metadata:
  name: $TOKEN_SECRET
  namespace: $NAMESPACE
  labels:
$(_labels)
$(_owned_by_service_account)
  annotations:
    kubernetes.io/service-account.name: $SERVICE_ACCOUNT
type: kubernetes.io/service-account-token
YAML
}

# A ClusterRole of our name that this script did not create is never adopted or deleted. With
# no flag, an earlier --discovery choice is kept and its rules converged to the current policy.
_detect_discovery() {
  local managed
  if "${KUBECTL[@]}" get clusterrole "$CLUSTER_ROLE" -o name >/dev/null 2>&1; then
    managed="$("${KUBECTL[@]}" get clusterrole "$CLUSTER_ROLE" -o jsonpath='{.metadata.labels.launchpad\.dev/managed}' 2>/dev/null || true)"
    [ "$managed" = true ] \
      || _fail "ClusterRole '$CLUSTER_ROLE' already exists and this script did not create it. Rename or remove it, then run the same command again. Nothing was changed."
    DISCOVERY_EXISTS=1
    [ "$DISCOVERY" != keep ] || DISCOVERY=on
  fi
  [ "$DISCOVERY" != keep ] || DISCOVERY=off
  if [ "$DISCOVERY" = on ]; then
    for check in "create clusterroles" "create clusterrolebindings"; do
      # shellcheck disable=SC2086
      [ "$("${KUBECTL[@]}" auth can-i $check 2>/dev/null || true)" = "yes" ] \
        || _fail "Your kubectl user cannot '$check' in context '$CONTEXT', which --discovery needs. Nothing was changed. Run this as a cluster admin, or without --discovery."
    done
  fi
}

# Cluster-scoped objects cannot be owned by a namespaced ServiceAccount, so these two are deleted
# by name (--no-discovery, or the undo in --help), not garbage-collected with it.
_discovery_manifests() {
  cat <<YAML
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: $CLUSTER_ROLE
  labels:
$(_labels)
    launchpad.dev/policy-version: "$POLICY_VERSION"
rules:
$DISCOVERY_RULES
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: $CLUSTER_ROLE
  labels:
$(_labels)
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: $CLUSTER_ROLE
subjects:
  - kind: ServiceAccount
    name: $SERVICE_ACCOUNT
    namespace: $NAMESPACE
YAML
}

# Agent mode: one Deployment running AS the launchpad-deployer ServiceAccount, dialling out to
# Launchpad. Its token Secret, ConfigMap (allowlist = the Role rules) and Deployment are owned by
# the ServiceAccount, so deleting the ServiceAccount removes the agent with the rest of the access.
_agent_manifests() {
  local allow_http_env=""
  local AGENT_CLUSTER_RULES_JSON="[]"
  # With --discovery the agent may also forward the ClusterRole's cluster-wide reads, nothing else.
  [ "${DISCOVERY:-off}" != on ] || AGENT_CLUSTER_RULES_JSON="$DISCOVERY_RULES_JSON"
  [ "$AGENT_ALLOW_HTTP" != "1" ] || allow_http_env='
            - name: LAUNCHPAD_AGENT_ALLOW_HTTP
              value: "1"'
  cat <<YAML
apiVersion: v1
kind: Secret
metadata:
  name: $AGENT_TOKEN_SECRET
  namespace: $NAMESPACE
  labels:
$(_labels)
    app.kubernetes.io/name: $AGENT_NAME
$(_owned_by_service_account)
type: Opaque
data:
  token: $(printf '%s' "$AGENT_TOKEN" | _b64)
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: $AGENT_NAME
  namespace: $NAMESPACE
  labels:
$(_labels)
    app.kubernetes.io/name: $AGENT_NAME
    launchpad.dev/policy-version: "$POLICY_VERSION"
$(_owned_by_service_account)
data:
  rules.json: |
    {"namespace_rules":$ROLE_RULES_JSON,"cluster_rules":$AGENT_CLUSTER_RULES_JSON}
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: $AGENT_NAME
  namespace: $NAMESPACE
  labels:
$(_labels)
    app.kubernetes.io/name: $AGENT_NAME
$(_owned_by_service_account)
spec:
  replicas: 1
  strategy:
    type: Recreate
  selector:
    matchLabels:
      app.kubernetes.io/name: $AGENT_NAME
  template:
    metadata:
      labels:
$(_labels | sed 's/^/    /')
        app.kubernetes.io/name: $AGENT_NAME
      annotations:
        launchpad.dev/agent-token-fingerprint: "${AGENT_TOKEN_FINGERPRINT:-dry-run}"
    spec:
      serviceAccountName: $SERVICE_ACCOUNT
      automountServiceAccountToken: true
      securityContext:
        runAsNonRoot: true
        runAsUser: 1001
        runAsGroup: 1001
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: agent
          image: $AGENT_IMAGE
          imagePullPolicy: IfNotPresent
          env:
            - name: LAUNCHPAD_URL
              value: "$AGENT_URL"
            - name: LAUNCHPAD_INFRA_ID
              value: "$LAUNCHPAD_INFRA_ID"
            - name: LAUNCHPAD_AGENT_PUBLIC_KEY
              value: "$AGENT_PUBLIC_KEY"
            - name: LAUNCHPAD_NAMESPACE
              valueFrom:
                fieldRef:
                  fieldPath: metadata.namespace$allow_http_env
          volumeMounts:
            - name: agent-token
              mountPath: /var/run/launchpad
              readOnly: true
            - name: agent-rules
              mountPath: /etc/launchpad
              readOnly: true
          resources:
            requests:
              cpu: 50m
              memory: 64Mi
            limits:
              cpu: 200m
              memory: 128Mi
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
      volumes:
        - name: agent-token
          secret:
            secretName: $AGENT_TOKEN_SECRET
        - name: agent-rules
          configMap:
            name: $AGENT_NAME
YAML
}

_read_service_account_uid() {
  SA_UID="$("${KUBECTL[@]}" -n "$NAMESPACE" get serviceaccount "$SERVICE_ACCOUNT" -o jsonpath='{.metadata.uid}' 2>/dev/null || true)"
  if [ -z "$SA_UID" ]; then
    [ "$DRY_RUN" = "1" ] || _fail "ServiceAccount $NAMESPACE/$SERVICE_ACCOUNT was applied but has no uid. Run the same command again."
    SA_UID="<uid of ServiceAccount $SERVICE_ACCOUNT>"
  fi
}

_b64() {
  base64 | tr -d '\n'
}

_pull_secret_manifest() {
  local host="${REGISTRY%%/*}" auth config
  auth="$(printf '%s:%s' "$LAUNCHPAD_REGISTRY_USERNAME" "$LAUNCHPAD_REGISTRY_PASSWORD" | _b64)"
  config="$(printf '{"auths":{"%s":{"auth":"%s"}}}' "$host" "$auth" | _b64)"
  cat <<YAML
apiVersion: v1
kind: Secret
metadata:
  name: $PULL_SECRET
  namespace: $NAMESPACE
  labels:
$(_labels)
$(_owned_by_service_account)
type: kubernetes.io/dockerconfigjson
data:
  .dockerconfigjson: $config
YAML
}

_apply() {
  local file="$1" shown="${2:-}"
  if [ "$DRY_RUN" = "1" ]; then
    echo "    would apply:"
    if [ -n "$shown" ]; then
      echo "      $shown"
    else
      sed 's/^/      /' "$file"
    fi
    return 0
  fi
  local out
  if ! out="$("${KUBECTL[@]}" apply -f - < "$file" 2>&1)"; then
    echo "" >&2
    echo "ERROR: kubectl apply failed:" >&2
    printf '%s\n' "$out" | sed 's/^/    /' >&2
    case "$out" in
      *Forbidden*|*forbidden*) echo "Run this as a cluster admin (it creates a namespace, a Role and a RoleBinding)." >&2 ;;
    esac
    echo "Everything done so far is safe to keep; fix the cause and run the same command again." >&2
    exit 1
  fi
  printf '%s\n' "$out" | sed 's/^/    /'
}

_read_token() {
  local attempt
  for attempt in $(seq 1 30); do
    TOKEN="$("${KUBECTL[@]}" -n "$NAMESPACE" get secret "$TOKEN_SECRET" -o jsonpath='{.data.token}' 2>/dev/null || true)"
    CA_DATA="$("${KUBECTL[@]}" -n "$NAMESPACE" get secret "$TOKEN_SECRET" -o jsonpath='{.data.ca\.crt}' 2>/dev/null || true)"
    [ -n "$TOKEN" ] && [ -n "$CA_DATA" ] && break
    [ "$attempt" = 30 ] && _fail "The cluster did not issue a token for $SERVICE_ACCOUNT within 30 seconds (Secret $NAMESPACE/$TOKEN_SECRET has no token). Check that the token controller is running."
    sleep "${LAUNCHPAD_RETRY_SLEEP:-1}"
  done
  TOKEN="$(printf '%s' "$TOKEN" | base64 -d 2>/dev/null || true)"
  [ -n "$TOKEN" ] || _fail "Secret $NAMESPACE/$TOKEN_SECRET holds a token that is not base64."
  echo "    token issued (not shown)"
}

_print_done() {
  echo ""
  echo "Done. Namespace $NAMESPACE is set up for Launchpad (policy v$POLICY_VERSION)."
  if [ "$DISCOVERY" = on ]; then
    echo "Launchpad can also list the rest of the cluster, read only (ClusterRole $CLUSTER_ROLE);"
    echo "run the same command with --no-discovery to take that back."
  fi
  echo "To undo later: delete_k8s_service_account.sh removes everything and checks nothing is left;"
  echo "kubectl -n $NAMESPACE delete serviceaccount $SERVICE_ACCOUNT removes only Launchpad's access."
  echo ""
}

_json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

_json_or_null() {
  if [ -n "$1" ]; then printf '"%s"' "$(_json_escape "$1")"; else printf 'null'; fi
}

_discovery_json() {
  if [ "$DISCOVERY" = on ]; then printf 'true'; else printf 'false'; fi
}

_post_callback() {
  local resp payload code body mock_json=false kind headers
  [ "$MOCK_MODE" = "1" ] && mock_json=true
  payload="$WORK_DIR/payload.json"
  resp="$WORK_DIR/response"
  if [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ]; then
    kind="onboarding"
    (umask 077; printf '{"infra_id":"%s","onboarding_token":"%s","provider":"byo","account_id":"%s","identity":{"server":"%s","ca_data":"%s","namespace":"%s","service_account":"%s","cluster_uid":"%s","ingress_class":"%s","ingress_namespace":%s,"registry":%s,"registry_insecure":%s,"discovery":%s,"connect_mode":"%s","exposure":"%s","base_domain":%s,"node_address":%s},"credentials":{"token":%s,"registry_username":%s,"registry_password":%s},"policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$LAUNCHPAD_ONBOARDING_TOKEN")" \
      "$(_json_escape "$CLUSTER_ID")" "$(_json_escape "$SERVER")" "$(_json_escape "$CA_DATA")" \
      "$(_json_escape "$NAMESPACE")" "$(_json_escape "$SERVICE_ACCOUNT")" "$(_json_escape "$CLUSTER_UID")" \
      "$(_json_escape "$INGRESS_CLASS")" "$(_json_or_null "$INGRESS_NAMESPACE")" "$(_json_or_null "$REGISTRY")" \
      "$REGISTRY_INSECURE" "$(_discovery_json)" "$CONNECT_MODE" "$EXPOSURE" "$(_json_or_null "$BASE_DOMAIN")" \
      "$(_json_or_null "$NODE_ADDRESS")" "$(_json_or_null "$TOKEN")" "$(_json_or_null "${LAUNCHPAD_REGISTRY_USERNAME:-}")" \
      "$(_json_or_null "${LAUNCHPAD_REGISTRY_PASSWORD:-}")" "$POLICY_VERSION" "$mock_json" > "$payload")
    echo "Reporting the connection to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 60 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -d @"$payload" || true)"
  else
    kind="policy-refresh"
    local rotate=false
    [ "$CONNECT_MODE" = "agent" ] && [ "${LAUNCHPAD_ROTATE_AGENT_TOKEN:-0}" = "1" ] && rotate=true
    printf '{"infra_id":"%s","provider":"byo","account_id":"%s","caller_arn":"%s","script":"create_k8s_service_account.sh","discovery":%s,"rotate_agent_token":%s,"policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$CLUSTER_ID")" \
      "$(_json_escape "$CALLER")" "$(_discovery_json)" "$rotate" "$POLICY_VERSION" "$mock_json" > "$payload"
    headers="$WORK_DIR/headers"
    (umask 077; printf 'X-API-Key: %s\n' "$LAUNCHPAD_API_KEY" > "$headers")
    echo "Reporting the policy refresh to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 15 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -H @"$headers" -d @"$payload" || true)"
  fi
  code="${code:-000}"
  body="$(cat "$resp" 2>/dev/null || true)"
  echo "Callback HTTP status: $code"
  case "$code" in
    200|201|202)
      if [ "$CONNECT_MODE" = "agent" ] && [ "$MOCK_MODE" != "1" ]; then
        if [ "$kind" = "onboarding" ] || [ "${LAUNCHPAD_ROTATE_AGENT_TOKEN:-0}" = "1" ]; then
          _install_agent "$body"
        fi
      fi
      _print_done
      if [ "$kind" = "onboarding" ] && [ "$CONNECT_MODE" = "agent" ]; then
        echo "The agent is starting in namespace $NAMESPACE (kubectl -n $NAMESPACE get pods -l app.kubernetes.io/name=$AGENT_NAME)."
        echo "Go back to the dashboard: it shows Connected once the agent checks in, then checks the Role."
      elif [ "$kind" = "onboarding" ]; then
        echo "Launchpad is connected. Go back to the dashboard: it checks the cluster and moves on by itself."
      elif [ "$CONNECT_MODE" = "agent" ] && [ "${LAUNCHPAD_ROTATE_AGENT_TOKEN:-0}" = "1" ]; then
        echo "Refresh recorded and the agent re-keyed: the old token no longer works; the agent restarts with the new one."
      else
        echo "Refresh recorded. Deploys can continue."
      fi
      return 0
      ;;
  esac
  _explain_callback_failure "$kind" "$code" "$body"
  exit 1
}

# Launchpad's reply to an agent-mode connection carries the agent token (once), the public key the
# agent verifies commands with, and the image to run. They go into the cluster, never on screen.
_json_field() {
  printf '%s' "$1" | tr -d '\n' | sed -n "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p"
}

_install_agent() {
  local body="$1"
  AGENT_TOKEN="$(_json_field "$body" token)"
  AGENT_PUBLIC_KEY="$(_json_field "$body" public_key)"
  AGENT_IMAGE="${LAUNCHPAD_AGENT_IMAGE:-$(_json_field "$body" image)}"
  case "$AGENT_TOKEN" in lpa_*) ;; *) _fail "Launchpad accepted the request but sent no agent token. Is this Launchpad new enough for agent mode? Run the command again." ;; esac
  AGENT_TOKEN_FINGERPRINT="$(printf '%s' "$AGENT_TOKEN" | sha256sum | cut -c1-16)"
  [ -n "$AGENT_PUBLIC_KEY" ] || _fail "Launchpad sent no agent public key. Run the command again."
  [[ "$AGENT_IMAGE" =~ ^[A-Za-z0-9][A-Za-z0-9./_:@-]*$ ]] || _fail "The agent image name is invalid ('$AGENT_IMAGE'). Set LAUNCHPAD_AGENT_IMAGE."
  _step "Agent $AGENT_NAME: token Secret, ConfigMap and Deployment (image $AGENT_IMAGE)"
  _agent_manifests > "$WORK_DIR/agent.yaml"
  _apply "$WORK_DIR/agent.yaml" "(Secret $AGENT_TOKEN_SECRET, ConfigMap and Deployment $AGENT_NAME; token hidden)"
}

_explain_callback_failure() {
  local kind="$1" code="$2" body="$3" message
  message="$(printf '%s' "$body" | sed -n 's/.*"error"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
  echo "" >&2
  echo "ERROR: Launchpad did not accept the $kind callback (HTTP $code)." >&2
  [ "$MOCK_MODE" = "1" ] || echo "       The namespace, ServiceAccount and Role are in place; only the report to Launchpad failed." >&2
  case "$code" in
    000) echo "       Could not reach $LAUNCHPAD_CALLBACK_URL. Check your connection and run the same command again." >&2 ;;
    429) echo "       Too many attempts. Wait a few minutes, then run the same command again." >&2 ;;
    *)
      if [ -n "$message" ]; then
        echo "       $message" >&2
      else
        echo "       Response: $body" >&2
      fi
      case "$body" in
        *expired*|*"already used"*|*"Invalid onboarding token"*)
          echo "       Open the infrastructure in the dashboard, click Show setup command, and run the new command." >&2 ;;
      esac
      ;;
  esac
}

main "$@"
