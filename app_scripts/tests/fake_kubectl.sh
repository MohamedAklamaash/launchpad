#!/bin/bash
# Stand-in `kubectl` for test_k8s_service_account_script.sh. Not shipped to customers.
#
# FAKE_KUBECTL_STATE            directory: calls.log (argv per call), applied.yaml (every apply's stdin)
# FAKE_KUBECTL_DENY             substring of an `auth can-i` check to answer "no" to
# FAKE_KUBECTL_INGRESS_CLASSES  `name default-flag` lines for `get ingressclass` (default: "nginx true")
# FAKE_KUBECTL_INGRESS_CONTROLLER  .spec.controller of a named IngressClass (default k8s.io/ingress-nginx)
# FAKE_KUBECTL_INGRESS_POD_NAMESPACE  namespace of the pods a `get pods -A -l <label>` finds (default: none)
# FAKE_KUBECTL_SERVER           kubeconfig server (default https://k8s.acme.example:6443)
# FAKE_KUBECTL_NODE_OS          .status.nodeInfo.osImage lines for `get nodes` (default: Amazon Linux)
# FAKE_KUBECTL_UNREACHABLE=1    every cluster call fails
# FAKE_KUBECTL_NO_TOKEN=1       the token Secret never gets a token
# FAKE_KUBECTL_FOREIGN_NAMESPACE  a namespace that exists without the launchpad managed-by label
# FAKE_KUBECTL_FOREIGN_CLUSTERROLE=1  a launchpad-discovery ClusterRole exists without the launchpad.dev/managed label
# FAKE_KUBECTL_EXISTING_CLUSTERROLE=1 a launchpad-discovery ClusterRole this script created exists already
# deleted.log records every `delete`
set -e
state="${FAKE_KUBECTL_STATE:?}"
printf '%s\n' "$*" >> "$state/calls.log"

args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --context|-n) shift ;;
    *) args+=("$1") ;;
  esac
  shift
done
set -- "${args[@]}"

if [ "$1 $2" = "config current-context" ]; then echo "kind-acme"; exit 0; fi
if [ "$1 $2" = "config view" ]; then printf '%s' "${FAKE_KUBECTL_SERVER:-https://k8s.acme.example:6443}"; exit 0; fi
[ "${FAKE_KUBECTL_UNREACHABLE:-0}" = 1 ] && { echo "Unable to connect to the server" >&2; exit 1; }

case "$1" in
  auth)
    shift 2
    case "$*" in *"${FAKE_KUBECTL_DENY:-<none>}"*) echo no ;; *) echo yes ;; esac
    ;;
  get)
    case "$2" in
      namespace)
        name="$3"
        owned=""
        if [ "$name" = kube-system ]; then printf '5b0c6e1a-6d4e-4b8f-9a0e-1f2e3d4c5b6a'; exit 0; fi
        if grep -qx "  name: $name" "$state/applied.yaml" 2>/dev/null; then owned=launchpad
        elif [ "$name" != "${FAKE_KUBECTL_FOREIGN_NAMESPACE:-}" ] && [ "$name" != ingress-nginx ] && [ "$name" != traefik ]; then
          echo "Error from server (NotFound): namespaces \"$name\" not found" >&2; exit 1
        fi
        case "$*" in *managed-by*) printf '%s' "$owned" ;; *) printf 'namespace/%s' "$name" ;; esac
        ;;
      ingressclass)
        if [ "${3:-}" = "-o" ]; then
          printf '%s\n' "${FAKE_KUBECTL_INGRESS_CLASSES-nginx true}"
        else
          printf '%s' "${FAKE_KUBECTL_INGRESS_CONTROLLER-k8s.io/ingress-nginx}"
        fi
        ;;
      nodes)
        case "$*" in
          *osImage*) printf '%s\n' "${FAKE_KUBECTL_NODE_OS-Amazon Linux 2023.6.20241212}" ;;
          *ExternalIP*) printf '' ;;
          *) printf '172.18.0.2\n172.18.0.3\n' ;;
        esac
        ;;
      pods)
        [ -z "${FAKE_KUBECTL_INGRESS_POD_NAMESPACE:-}" ] || printf '%s\n' "$FAKE_KUBECTL_INGRESS_POD_NAMESPACE"
        ;;
      serviceaccount)
        grep -q "kind: ServiceAccount" "$state/applied.yaml" 2>/dev/null && printf '7d2f9c4e-1b3a-4c5d-8e6f-0a1b2c3d4e5f'
        ;;
      clusterrole)
        if [ "${FAKE_KUBECTL_FOREIGN_CLUSTERROLE:-0}" = 1 ]; then
          case "$*" in *managed*) printf '' ;; *) printf 'clusterrole.rbac.authorization.k8s.io/%s' "$3" ;; esac
        elif { [ "${FAKE_KUBECTL_EXISTING_CLUSTERROLE:-0}" = 1 ] && ! grep -q "clusterrolebinding,clusterrole" "$state/deleted.log" 2>/dev/null; } \
             || grep -q "kind: ClusterRole$" "$state/applied.yaml" 2>/dev/null; then
          case "$*" in *managed*) printf 'true' ;; *) printf 'clusterrole.rbac.authorization.k8s.io/%s' "$3" ;; esac
        else
          echo "Error from server (NotFound): clusterroles.rbac.authorization.k8s.io \"$3\" not found" >&2; exit 1
        fi
        ;;
      secret)
        [ "${FAKE_KUBECTL_NO_TOKEN:-0}" = 1 ] && exit 0
        case "$*" in
          *'.data.token'*) printf '%s' "$(printf 'eyJhbGciOiJSUzI1NiJ9.fake-sa-token.sig-never-printed' | base64 | tr -d '\n')" ;;
          *'.data.ca'*) printf 'LS0tLS1CRUdJTiBDRVJUSUZJQ0FURS0tLS0tCg==' ;;
        esac
        ;;
    esac
    ;;
  delete)
    shift
    printf '%s\n' "$*" >> "$state/deleted.log"
    echo "deleted"
    ;;
  apply)
    cat >> "$state/applied.yaml"
    echo "---" >> "$state/applied.yaml"
    echo "applied"
    ;;
  *) echo "fake kubectl: unexpected call: $*" >&2; exit 3 ;;
esac
