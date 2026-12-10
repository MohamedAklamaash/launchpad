#!/usr/bin/env bash
# Proves the generic Kubernetes deploy path on a real kind cluster: creates the cluster with
# ingress-nginx, builds and loads two sample image versions, runs
# application-service/api/tests/test_k8s_kind_lane.py against it, then deletes everything it made.
#   usage: deploy/k8s-kind/run-kind-lane.sh            (from the repo root; needs docker, kind, kubectl)
#   KEEP=1 keeps the cluster for debugging. PYTHON picks the interpreter (default python3).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
CLUSTER="${KIND_CLUSTER:-lp-mc-k8s}"
HOST_PORT="${HOST_PORT:-18480}"
IMAGE="launchpad-kind-sample"
INGRESS_NGINX="https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.11.3/deploy/static/provider/kind/deploy.yaml"
work="$(mktemp -d)"

cleanup() {
    if [ "${KEEP:-0}" != 1 ]; then
        kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
        docker rmi "$IMAGE:v1" "$IMAGE:v2" >/dev/null 2>&1 || true
    fi
    rm -rf "$work"
}
trap cleanup EXIT

cat > "$work/kind.yaml" <<YAML
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
    kubeadmConfigPatches:
      - |
        kind: InitConfiguration
        nodeRegistration:
          kubeletExtraArgs:
            node-labels: "ingress-ready=true"
    extraPortMappings:
      - containerPort: 80
        hostPort: ${HOST_PORT}
        listenAddress: "127.0.0.1"
        protocol: TCP
YAML

echo "==> kind cluster $CLUSTER (ingress on 127.0.0.1:$HOST_PORT)"
kind create cluster --name "$CLUSTER" --config "$work/kind.yaml" --wait 120s
kind get kubeconfig --name "$CLUSTER" > "$work/kubeconfig"
export KUBECONFIG="$work/kubeconfig"

echo "==> ingress-nginx"
kubectl apply -f "$INGRESS_NGINX" >/dev/null
kubectl -n ingress-nginx wait --for=condition=complete job/ingress-nginx-admission-create --timeout=180s
kubectl -n ingress-nginx wait --for=condition=complete job/ingress-nginx-admission-patch --timeout=180s
kubectl -n ingress-nginx wait --for=condition=ready pod --selector=app.kubernetes.io/component=controller --timeout=180s

echo "==> sample images"
for version in v1 v2; do
    docker build -q --build-arg "APP_VERSION=$version" -t "$IMAGE:$version" "$here/sample-app" >/dev/null
    kind load docker-image --name "$CLUSTER" "$IMAGE:$version" >/dev/null
done

echo "==> brokered-access identity (what infrastructure-service would mint for GKE/AKS)"
kubectl create serviceaccount launchpad-broker-lane -n default >/dev/null
kubectl create clusterrolebinding launchpad-broker-lane --clusterrole=cluster-admin \
    --serviceaccount=default:launchpad-broker-lane >/dev/null
LAUNCHPAD_KIND_BEARER="$(kubectl create token launchpad-broker-lane -n default --duration=1h)"
LAUNCHPAD_KIND_SERVER="$(kubectl config view --raw -o jsonpath='{.clusters[0].cluster.server}')"
LAUNCHPAD_KIND_CA="$(kubectl config view --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')"
export LAUNCHPAD_KIND_BEARER LAUNCHPAD_KIND_SERVER LAUNCHPAD_KIND_CA

echo "==> kind lane"
cd "$repo/deployment-services/application-service"
LAUNCHPAD_KIND_KUBECONFIG="$work/kubeconfig" LAUNCHPAD_KIND_INGRESS_URL="http://127.0.0.1:$HOST_PORT" \
    LAUNCHPAD_KIND_IMAGE="$IMAGE" "${PYTHON:-python3}" -m pytest -q -p no:cacheprovider \
    api/tests/test_k8s_kind_lane.py api/tests/test_k8s_kind_brokered_access.py -rA
