#!/usr/bin/env bash
# Proves the generic Kubernetes deploy path on a real kind cluster: creates the cluster with
# ingress-nginx, builds and loads two sample image versions, runs
# application-service/api/tests/test_k8s_kind_lane.py against it, then proves bring-your-own
# Kubernetes end to end: app_scripts/create_k8s_service_account.sh onboards the cluster, and
# deploys run with only the namespace-scoped token it issued. Deletes everything it made.
# Then proves AGENT mode: the Launchpad side is forbidden to dial the API server (no private-endpoint
# switch), and deploys run through the in-cluster agent (k8s-agent/, built here and loaded into kind)
# that dials out to a live infrastructure-service on the host.
#   usage: deploy/k8s-kind/run-kind-lane.sh            (from the repo root; needs docker, kind, kubectl)
#   KEEP=1 keeps the cluster for debugging. PYTHON picks the interpreter (default python3).
#   LANE=direct runs only the direct-mode half (everything above the agent), LANE=agent only agent mode;
#   both share the cluster, ingress, sample images and authenticated registry setup. Default LANE=all.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
LANE="${LANE:-all}"
case "$LANE" in all|direct|agent) ;; *) echo "LANE must be all, direct or agent (got: $LANE)" >&2; exit 2 ;; esac
lane_on() { [ "$LANE" = all ] || [ "$LANE" = "$1" ]; }
retry() {
    local attempt
    for attempt in 1 2 3; do
        "$@" && return 0
        echo "retry $attempt/3 failed: $*" >&2
        sleep $((attempt * 5))
    done
    return 1
}
CLUSTER="${KIND_CLUSTER:-lp-mc-k8s}"
HOST_PORT="${HOST_PORT:-18480}"
IMAGE="launchpad-kind-sample"
AGENT_IMAGE="launchpad-k8s-agent:lane"
# An authenticated registry the cluster pulls bring-your-own images from, with only the pull
# secret the onboarding script creates (kind's containerd reaches it over plain HTTP on the kind network).
REGISTRY="${CLUSTER}-registry"
REGISTRY_PORT="${REGISTRY_PORT:-$((HOST_PORT + 1))}"
REGISTRY_USER="launchpad-lane"
REGISTRY_PASSWORD="$(head -c 18 /dev/urandom | base64 | tr -d '/+=')"
BYO_REPO="launchpad/sample"
INGRESS_NGINX="https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.11.3/deploy/static/provider/kind/deploy.yaml"
work="$(mktemp -d)"

# A hung test must fail in minutes with every thread's stack and the captured output, not hold the
# job to its timeout. pytest-timeout (CI installs it) kills the run via a watchdog thread; without
# it, only the built-in faulthandler dump is available.
TEST_TIMEOUT_SECONDS="${TEST_TIMEOUT_SECONDS:-600}"
if "${PYTHON:-python3}" -c "import pytest_timeout" 2>/dev/null; then
    PYTEST_GUARD=(--timeout="$TEST_TIMEOUT_SECONDS" --timeout-method=thread)
else
    echo "pytest-timeout is not installed: a hung test is dumped but not stopped" >&2
    PYTEST_GUARD=(-o "faulthandler_timeout=$TEST_TIMEOUT_SECONDS")
fi

dump_cluster_state() {
    echo "==> cluster state at exit" >&2
    docker ps -a --format 'table {{.Names}}\t{{.Status}}' >&2 || true
    kubectl get pods,jobs,pvc,svc -A -o wide >&2 || true
    kubectl get events -A --sort-by=.lastTimestamp 2>&1 | tail -60 >&2 || true
    local pod
    for pod in $(kubectl get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded -o jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name}{"\n"}{end}' 2>/dev/null); do
        echo "--- logs ${pod}" >&2
        kubectl logs -n "${pod%%/*}" "${pod##*/}" --all-containers --tail=40 >&2 2>&1 || true
    done
}

# A step the CI runner kills at its timeout leaves no trace. Ending the run ourselves a few minutes
# earlier lets the EXIT trap print what the cluster was doing when it stopped making progress.
LANE_DEADLINE_SECONDS="${LANE_DEADLINE_SECONDS:-1200}"
trap 'echo "FAIL: lane deadline of ${LANE_DEADLINE_SECONDS}s reached" >&2; exit 124' TERM
( sleep "$LANE_DEADLINE_SECONDS"; kill -TERM $$; pkill -TERM -P $$ ) &
deadline_pid=$!

cleanup() {
    local status=$?
    kill "$deadline_pid" 2>/dev/null || true
    [ "$status" = 0 ] || [ "${KEEP:-0}" = 1 ] || dump_cluster_state
    if [ "${KEEP:-0}" != 1 ]; then
        kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
        docker rm -f "$REGISTRY" >/dev/null 2>&1 || true
        docker rmi "$IMAGE:v1" "$IMAGE:v2" "$AGENT_IMAGE" "127.0.0.1:$REGISTRY_PORT/lane/buildkit:rootless" \
            "127.0.0.1:$REGISTRY_PORT/lane/fetch:busybox" "127.0.0.1:$REGISTRY_PORT/$BYO_REPO:byo-v1" \
            "127.0.0.1:$REGISTRY_PORT/$BYO_REPO:byo-v2" >/dev/null 2>&1 || true
    fi
    rm -rf "$work"
}
trap cleanup EXIT

cat > "$work/kind.yaml" <<YAML
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
containerdConfigPatches:
  - |-
    [plugins."io.containerd.grpc.v1.cri".registry]
      config_path = "/etc/containerd/certs.d"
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

# Builder images reach the cluster the way an on-prem mirror would: pushed into the lane's
# authenticated registry (set up below) and pulled with the scripted pull secret. kind's own image
# loader cannot import Docker Hub manifest lists that carry attestations, so it is not used here.
UPSTREAM_BUILDKIT_IMAGE="${UPSTREAM_BUILDKIT_IMAGE:-moby/buildkit:v0.18.2-rootless}"
UPSTREAM_FETCH_IMAGE="${UPSTREAM_FETCH_IMAGE:-busybox:1.37.0}"
BUILDKIT_IMAGE="$REGISTRY:5000/lane/buildkit:rootless"
BUILD_FETCH_IMAGE="$REGISTRY:5000/lane/fetch:busybox"
export BUILDKIT_IMAGE BUILD_FETCH_IMAGE

echo "==> nginx sidecar image (pulled on the host, so a registry data cap on the cluster's pull cannot stall every deploy)"
nginx_image="$("${PYTHON:-python3}" - "$repo/deployment-services/application-service/api/k8s/deployer.py" <<'PY'
import re, sys
body = re.search(r"NGINX_IMAGE = \((.*?)\)", open(sys.argv[1]).read(), re.S).group(1)
print("".join(re.findall(r'"([^"]+)"', body)))
PY
)"
node="$CLUSTER-control-plane"
import_into_node() { # image-ref base-name
    docker save "$1" -o "$work/nginx.tar"
    docker cp "$work/nginx.tar" "$node:/nginx.tar"
    # `kind load` imports every platform of the manifest list and fails on the ones that were not pulled.
    docker exec --privileged "$node" ctr --namespace=k8s.io images import --digests \
        --base-name "$2" --snapshotter=overlayfs /nginx.tar >/dev/null
    docker exec "$node" rm -f /nginx.tar
}
if retry docker pull -q --platform linux/amd64 "$nginx_image" >/dev/null; then
    import_into_node "$nginx_image" "${nginx_image%@*}"
else
    # public.ecr.aws caps anonymous bandwidth per runner IP. The lane exercises the deployer, not the
    # sidecar's bytes, so stand in an official nginx under the pinned name when ECR refuses.
    echo "    WARNING: $nginx_image could not be pulled; using docker.io/library/nginx:stable-alpine under that name" >&2
    printf 'FROM docker.io/library/nginx:stable-alpine\n' | retry docker build -q -t lane-nginx-stand-in:1 - >/dev/null
    kind load docker-image --name "$CLUSTER" lane-nginx-stand-in:1 >/dev/null
    docker exec "$node" ctr --namespace=k8s.io images tag --force docker.io/library/lane-nginx-stand-in:1 "$nginx_image" >/dev/null
fi
docker exec "$node" ctr --namespace=k8s.io images ls -q | grep -qxF "$nginx_image" \
    || { echo "FAIL: the nginx sidecar image is not in the node under its digest name" >&2; exit 1; }

echo "==> sample images"
for version in v1 v2; do
    retry docker build -q --build-arg "APP_VERSION=$version" -t "$IMAGE:$version" "$here/sample-app" >/dev/null
    kind load docker-image --name "$CLUSTER" "$IMAGE:$version" >/dev/null
done

echo "==> authenticated registry $REGISTRY (pull secret only; anonymous pulls refused)"
mkdir -p "$work/registry-auth"
docker run --rm --entrypoint htpasswd httpd:2.4.62-alpine -Bbn "$REGISTRY_USER" "$REGISTRY_PASSWORD" \
    > "$work/registry-auth/htpasswd"
docker run -d --name "$REGISTRY" -p "127.0.0.1:$REGISTRY_PORT:5000" -v "$work/registry-auth:/auth:ro" \
    -e REGISTRY_AUTH=htpasswd -e REGISTRY_AUTH_HTPASSWD_REALM=launchpad-lane \
    -e REGISTRY_AUTH_HTPASSWD_PATH=/auth/htpasswd registry:2.8.3 >/dev/null
docker network connect kind "$REGISTRY"
for node in $(kind get nodes --name "$CLUSTER"); do
    docker exec "$node" mkdir -p "/etc/containerd/certs.d/$REGISTRY:5000"
    printf '[host."http://%s:5000"]\n  capabilities = ["pull", "resolve"]\n' "$REGISTRY" \
        | docker exec -i "$node" tee "/etc/containerd/certs.d/$REGISTRY:5000/hosts.toml" >/dev/null
done
for _ in $(seq 1 30); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$REGISTRY_PORT/v2/")" = 401 ] && break
    sleep 1
done
[ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$REGISTRY_PORT/v2/")" = 401 ] \
    || { echo "FAIL: registry does not demand credentials" >&2; exit 1; }
printf '%s' "$REGISTRY_PASSWORD" | docker login -u "$REGISTRY_USER" --password-stdin "127.0.0.1:$REGISTRY_PORT" >/dev/null
for version in v1 v2; do
    docker tag "$IMAGE:$version" "127.0.0.1:$REGISTRY_PORT/$BYO_REPO:byo-$version"
    docker push -q "127.0.0.1:$REGISTRY_PORT/$BYO_REPO:byo-$version" >/dev/null
done
if lane_on direct; then
echo "==> builder images mirrored into the lane registry (as an on-prem mirror would)"
for pair in "$UPSTREAM_BUILDKIT_IMAGE=lane/buildkit:rootless" "$UPSTREAM_FETCH_IMAGE=lane/fetch:busybox"; do
    upstream="${pair%%=*}"; mirrored="127.0.0.1:$REGISTRY_PORT/${pair#*=}"
    docker image inspect "$upstream" >/dev/null 2>&1 || retry docker pull -q --platform linux/amd64 "$upstream" >/dev/null
    docker tag "$upstream" "$mirrored"
    docker push -q "$mirrored" >/dev/null
done
fi
docker logout "127.0.0.1:$REGISTRY_PORT" >/dev/null

if lane_on direct; then
echo "==> brokered-access identity (what infrastructure-service would mint for GKE/AKS)"
kubectl create serviceaccount launchpad-broker-lane -n default >/dev/null
kubectl create clusterrolebinding launchpad-broker-lane --clusterrole=cluster-admin \
    --serviceaccount=default:launchpad-broker-lane >/dev/null
LAUNCHPAD_KIND_BEARER="$(kubectl create token launchpad-broker-lane -n default --duration=1h)"
LAUNCHPAD_KIND_SERVER="$(kubectl config view --raw -o jsonpath='{.clusters[0].cluster.server}')"
LAUNCHPAD_KIND_CA="$(kubectl config view --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')"
export LAUNCHPAD_KIND_BEARER LAUNCHPAD_KIND_SERVER LAUNCHPAD_KIND_CA

echo "==> bring-your-own cluster: app_scripts/create_k8s_service_account.sh against kind"
# A localhost stand-in for Launchpad's onboarding callback captures the body the script sends
# (the token travels only there); the infrastructure-service half feeds it to the real view.
(umask 077; : > "$work/byo-callback.json")
"${PYTHON:-python3}" - "$work/byo-callback.json" "$work/callback-port" <<'PY' &
import http.server, sys
out, port_file = sys.argv[1], sys.argv[2]
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        open(out, "wb").write(body)
        self.send_response(202); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(b'{"status":"accepted"}')
    def log_message(self, *a): pass
server = http.server.HTTPServer(("127.0.0.1", 0), H)
open(port_file, "w").write(str(server.server_port))
server.serve_forever()
PY
callback_pid=$!
for _ in $(seq 1 50); do [ -s "$work/callback-port" ] && break; sleep 0.1; done
byo_env=(LAUNCHPAD_INFRA_ID=00000000-0000-4000-8000-000000000000 LAUNCHPAD_ONBOARDING_TOKEN=kind-lane
         LAUNCHPAD_CLUSTER_ID=kind-lane LAUNCHPAD_NAMESPACE=lp-byo "LAUNCHPAD_REGISTRY=$REGISTRY:5000/$BYO_REPO"
         "LAUNCHPAD_REGISTRY_USERNAME=$REGISTRY_USER" "LAUNCHPAD_REGISTRY_PASSWORD=$REGISTRY_PASSWORD"
         LAUNCHPAD_REGISTRY_INSECURE=1 LAUNCHPAD_BASE_DOMAIN=lane.test
         "LAUNCHPAD_CALLBACK_URL=http://127.0.0.1:$(cat "$work/callback-port")/api/infrastructures/onboarding/callback")
env "${byo_env[@]}" bash "$repo/app_scripts/create_k8s_service_account.sh" > "$work/byo-script.log"
env "${byo_env[@]}" bash "$repo/app_scripts/create_k8s_service_account.sh" > "$work/byo-script-rerun.log"
sa="system:serviceaccount:lp-byo:launchpad-deployer"
token="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["credentials"]["token"])' "$work/byo-callback.json")"
if grep -qF -e "$token" -e "$REGISTRY_PASSWORD" "$work/byo-script.log" "$work/byo-script-rerun.log"; then
    echo "FAIL: the script printed the ServiceAccount token or the registry password" >&2; exit 1
fi
for allowed in "create deployments -n lp-byo" "patch deployments -n lp-byo" "get pods --subresource=log -n lp-byo" \
               "create jobs.batch -n lp-byo" \
               "create ingresses.networking.k8s.io -n lp-byo" "delete networkpolicies.networking.k8s.io -n lp-byo" \
               "list services -n lp-byo" "delete persistentvolumeclaims -n lp-byo" \
               "delete serviceaccounts/launchpad-deployer -n lp-byo"; do
    # shellcheck disable=SC2086
    [ "$(kubectl auth can-i $allowed --as="$sa")" = yes ] || { echo "FAIL: Role lacks: $allowed" >&2; exit 1; }
done
# metrics.k8s.io is not served on kind (no metrics-server), so kubectl cannot name its resources here;
# the connection check below asks the API server about that grant with a raw SelfSubjectAccessReview.
for denied in "create namespaces" "delete namespaces" "get secrets -n lp-byo" "create deployments -n default" \
              "create roles -n lp-byo" "create rolebindings -n lp-byo" "list nodes" "create pods/exec -n lp-byo" \
              "delete serviceaccounts/default -n lp-byo" "delete roles -n lp-byo" "delete rolebindings -n lp-byo" \
              "delete secrets -n lp-byo" "get persistentvolumes"; do
    # shellcheck disable=SC2086
    [ "$(kubectl auth can-i $denied --as="$sa" || true)" = no ] || { echo "FAIL: Role allows: $denied" >&2; exit 1; }
done
echo "    least privilege confirmed with kubectl auth can-i"

echo "==> bring-your-own cluster: --discovery adds the read-only ClusterRole and nothing else"
env "${byo_env[@]}" bash "$repo/app_scripts/create_k8s_service_account.sh" --discovery > "$work/byo-script-discovery.log"
if grep -qF -e "$token" -e "$REGISTRY_PASSWORD" "$work/byo-script-discovery.log"; then
    echo "FAIL: the --discovery run printed the ServiceAccount token or the registry password" >&2; exit 1
fi
for allowed in "list nodes" "list namespaces" "list deployments.apps -n default" "list services -n kube-system" \
               "list ingresses.networking.k8s.io -n default" "get persistentvolumes" "list storageclasses.storage.k8s.io"; do
    # shellcheck disable=SC2086
    [ "$(kubectl auth can-i $allowed --as="$sa")" = yes ] || { echo "FAIL: discovery ClusterRole lacks: $allowed" >&2; exit 1; }
done
for denied in "get secrets -n lp-byo" "list secrets -n default" "list configmaps -n default" "create deployments -n default" \
              "delete nodes" "create pods/exec -n default" "get pods --subresource=log -n default" "list pods -n default" \
              "create namespaces" "delete persistentvolumes"; do
    # shellcheck disable=SC2086
    [ "$(kubectl auth can-i $denied --as="$sa" || true)" = no ] || { echo "FAIL: discovery ClusterRole allows: $denied" >&2; exit 1; }
done
[ "$(kubectl get clusterrole launchpad-discovery -o jsonpath='{.metadata.labels.launchpad\.dev/managed}')" = true ] \
    || { echo "FAIL: launchpad-discovery ClusterRole is not labelled" >&2; exit 1; }
[ "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["identity"]["discovery"])' "$work/byo-callback.json")" = True ] \
    || { echo "FAIL: the --discovery run did not report discovery in the callback" >&2; exit 1; }
echo "    cluster-wide reads allowed, nothing else; kubectl auth can-i"
kill "$callback_pid"

echo "==> kind lane"
export LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS=true
(cd "$repo/deployment-services/infrastructure-service" && \
    LAUNCHPAD_BYO_CALLBACK="$work/byo-callback.json" LAUNCHPAD_BYO_ACCESS_OUT="$work/byo-access.json" \
    "${PYTHON:-python3}" -m pytest -q "${PYTEST_GUARD[@]}" -p no:cacheprovider api/tests/test_byo_kind_lane.py -rA)
LANE_HOST_IP="$(docker network inspect kind --format '{{range .IPAM.Config}}{{.Gateway}} {{end}}' | tr ' ' '\n' | grep -E '^[0-9]+\.' | head -1)"
cd "$repo/deployment-services/application-service"
LAUNCHPAD_KIND_KUBECONFIG="$work/kubeconfig" LAUNCHPAD_KIND_INGRESS_URL="http://127.0.0.1:$HOST_PORT" \
    LAUNCHPAD_KIND_IMAGE="$IMAGE" LAUNCHPAD_BYO_ACCESS="$work/byo-access.json" LAUNCHPAD_AGENT_HOST_IP="$LANE_HOST_IP" \
    LAUNCHPAD_KIND_SAMPLE_APP="$here/sample-app" \
    LAUNCHPAD_BYO_IMAGE="$REGISTRY:5000/$BYO_REPO" "${PYTHON:-python3}" -m pytest -q "${PYTEST_GUARD[@]}" \
    -p no:cacheprovider api/tests/test_k8s_kind_lane.py api/tests/test_k8s_kind_brokered_access.py \
    api/tests/test_byo_kind_lane.py -rA

echo "==> bring-your-own teardown: MetalLB with a one-address pool"
cd "$repo"
METALLB="https://raw.githubusercontent.com/metallb/metallb/v0.14.9/config/manifests/metallb-native.yaml"
kubectl apply -f "$METALLB" >/dev/null
kubectl -n metallb-system wait --for=condition=ready pod --selector=app=metallb --timeout=180s >/dev/null
subnets="$(docker network inspect kind -f '{{range .IPAM.Config}}{{.Subnet}}{{"\n"}}{{end}}')"
subnet="$(grep -m1 '\.' <<<"$subnets")"
LB_IP="$("${PYTHON:-python3}" -c 'import ipaddress,sys; print(ipaddress.ip_network(sys.argv[1])[-10])' "$subnet")"
for _ in $(seq 1 30); do
    kubectl apply -f - >/dev/null 2>&1 <<YAML && break
apiVersion: metallb.io/v1beta1
kind: IPAddressPool
metadata: {name: lane-one, namespace: metallb-system}
spec: {addresses: ["$LB_IP/32"]}
---
apiVersion: metallb.io/v1beta1
kind: L2Advertisement
metadata: {name: lane-one, namespace: metallb-system}
YAML
    sleep 2
done

echo "==> seed the namespace: app with a Delete and a Retain volume, a LoadBalancer Service"
labels="launchpad.dev/managed: \"true\"
    launchpad.dev/infra: \"00000000-0000-4000-8000-000000000000\""
kubectl apply -f - >/dev/null <<YAML
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata: {name: lane-retain}
provisioner: rancher.io/local-path
reclaimPolicy: Retain
volumeBindingMode: WaitForFirstConsumer
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: lane-data
  namespace: lp-byo
  labels:
    $labels
spec: {accessModes: [ReadWriteOnce], storageClassName: standard, resources: {requests: {storage: 1Gi}}}
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: lane-keep
  namespace: lp-byo
  labels:
    $labels
spec: {accessModes: [ReadWriteOnce], storageClassName: lane-retain, resources: {requests: {storage: 1Gi}}}
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: lane-app
  namespace: lp-byo
  labels:
    $labels
spec:
  replicas: 1
  selector: {matchLabels: {app: lane-app}}
  template:
    metadata: {labels: {app: lane-app}}
    spec:
      securityContext: {runAsNonRoot: true, runAsUser: 10001}
      containers:
        - name: app
          image: $IMAGE:v1
          imagePullPolicy: Never
          ports: [{containerPort: 8080}]
          volumeMounts: [{name: data, mountPath: /data}, {name: keep, mountPath: /keep}]
      volumes:
        - {name: data, persistentVolumeClaim: {claimName: lane-data}}
        - {name: keep, persistentVolumeClaim: {claimName: lane-keep}}
---
apiVersion: v1
kind: Service
metadata:
  name: lane-lb
  namespace: lp-byo
  labels:
    $labels
spec: {type: LoadBalancer, selector: {app: lane-app}, ports: [{port: 80, targetPort: 8080}]}
YAML
kubectl -n lp-byo wait --for=jsonpath='{.status.phase}'=Bound pvc/lane-data pvc/lane-keep --timeout=180s >/dev/null
kubectl -n lp-byo wait --for=jsonpath='{.status.loadBalancer.ingress[0].ip}'="$LB_IP" service/lane-lb --timeout=120s >/dev/null
KEEP_PV="$(kubectl -n lp-byo get pvc lane-keep -o jsonpath='{.spec.volumeName}')"
DATA_PV="$(kubectl -n lp-byo get pvc lane-data -o jsonpath='{.spec.volumeName}')"
echo "    LoadBalancer lane-lb has $LB_IP; volumes $DATA_PV (Delete), $KEEP_PV (Retain)"

echo "==> Launchpad-side teardown with only the scripted token (ByoTeardown over DirectClusterOps)"
(cd "$repo/deployment-services/infrastructure-service" && \
    LAUNCHPAD_BYO_CALLBACK="$work/byo-callback.json" LAUNCHPAD_BYO_TEARDOWN_LANE=1 \
    LAUNCHPAD_BYO_TEARDOWN_OUT="$work/byo-teardown.json" \
    "${PYTHON:-python3}" -m pytest -q "${PYTEST_GUARD[@]}" -p no:cacheprovider api/tests/test_byo_teardown_kind_lane.py -rA)
fail() { echo "FAIL: $*" >&2; exit 1; }
[ -z "$(kubectl -n lp-byo get deployments,services,ingresses,persistentvolumeclaims,networkpolicies -o name)" ] \
    || fail "namespace not empty after Launchpad teardown: $(kubectl -n lp-byo get all,pvc -o name | tr '\n' ' ')"
kubectl get pv "$DATA_PV" >/dev/null 2>&1 && fail "Delete volume $DATA_PV outlived its claim"
[ "$(kubectl get pv "$KEEP_PV" -o jsonpath='{.status.phase}')" = Released ] || fail "Retain volume $KEEP_PV should be Released"
[ "$(curl -s -o /dev/null -w '%{http_code}' -k -H "Authorization: Bearer $token" "$LAUNCHPAD_KIND_SERVER/api/v1/namespaces/lp-byo/pods")" = 401 ] \
    || fail "the cluster still accepts Launchpad's token after revoke"
kubectl -n lp-byo get serviceaccount,role,rolebinding launchpad-deployer >/dev/null 2>&1 && fail "access objects survived revoke"
kubectl -n lp-byo get secret launchpad-deployer-token launchpad-registry >/dev/null 2>&1 && fail "owned Secrets survived revoke"
kubectl create namespace lp-ip-probe >/dev/null
kubectl -n lp-ip-probe create service loadbalancer ip-probe --tcp=80:80 >/dev/null
kubectl -n lp-ip-probe wait --for=jsonpath='{.status.loadBalancer.ingress[0].ip}'="$LB_IP" service/ip-probe --timeout=60s >/dev/null \
    || fail "the load balancer address $LB_IP was not released"
kubectl delete namespace lp-ip-probe --wait=true >/dev/null
echo "    namespace emptied, Delete volume gone, $LB_IP released (reused by a new Service), token now 401"

echo "==> customer removal script: stuck namespace is reported, never force-finalized"
kubectl -n lp-byo create configmap lane-held >/dev/null
kubectl -n lp-byo patch configmap lane-held --type=merge -p '{"metadata":{"finalizers":["launchpad.dev/lane-hold"]}}' >/dev/null
remove=(env LAUNCHPAD_NAMESPACE=lp-byo LAUNCHPAD_INFRA_ID=00000000-0000-4000-8000-000000000000
        bash "$repo/app_scripts/delete_k8s_service_account.sh")
set +e
"${remove[@]}" --yes --timeout 20 > "$work/remove-stuck.log" 2>&1
code=$?
set -e
[ "$code" = 3 ] || { cat "$work/remove-stuck.log"; fail "stuck namespace should exit 3, got $code"; }
grep -q 'configmap/lane-held: \["launchpad.dev/lane-hold"\]' "$work/remove-stuck.log" || fail "stuck report does not name the holder"
[ "$(kubectl get namespace lp-byo -o jsonpath='{.status.phase}')" = Terminating ] || fail "namespace should still be terminating"
[ "$(kubectl -n lp-byo get configmap lane-held -o jsonpath='{.metadata.finalizers}')" = '["launchpad.dev/lane-hold"]' ] \
    || fail "the script removed a finalizer"
echo "    reported with exit 3; finalizer untouched"

echo "==> the holder's controller finishes; removal completes, Retain volume deleted with its disk"
kubectl -n lp-byo patch configmap lane-held --type=merge -p '{"metadata":{"finalizers":null}}' >/dev/null
"${remove[@]}" --yes --delete-retained-volumes --timeout 120 > "$work/remove.log" 2>&1 \
    || { cat "$work/remove.log"; fail "removal did not finish cleanly"; }
kubectl get namespace lp-byo >/dev/null 2>&1 && fail "namespace lp-byo still exists"
kubectl get pv "$KEEP_PV" >/dev/null 2>&1 && fail "Retain volume $KEEP_PV still exists"
"${remove[@]}" --verify --json "$work/certificate.json" > "$work/verify.log" 2>&1 \
    || { cat "$work/verify.log"; fail "verifier found leftovers"; }
"${PYTHON:-python3}" - "$work/certificate.json" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
assert report["ok"] is True and report["leftovers"] == [] and report["unchecked_scopes"] == [], report
print("    certificate:", json.dumps({k: report[k] for k in ("ok", "usd_per_day_total", "checked_scopes")}))
PY
[ -z "$(kubectl get all,pvc,configmaps,secrets,serviceaccounts,roles,rolebindings -A -l launchpad.dev/infra=00000000-0000-4000-8000-000000000000 -o name)" ] \
    || fail "labelled objects remain"
kubectl get clusterrolebinding launchpad-discovery >/dev/null 2>&1 && fail "discovery ClusterRoleBinding survived removal"
kubectl get clusterrole launchpad-discovery >/dev/null 2>&1 && fail "discovery ClusterRole survived removal"
kubectl delete storageclass lane-retain >/dev/null
echo "    nothing left: namespace, volumes, load balancer address, access and cluster-wide discovery all gone"

fi

if lane_on agent; then
echo "==> agent image $AGENT_IMAGE (k8s-agent/)"
# The Dockerfile's default base registry (public.ecr.aws) answers shared runner IPs with
# "toomanyrequests: Data limit exceeded" now and then, and retrying the same registry does not help.
# Try registries that do not share that quota, in this order.
build_agent_image() {
    local base
    for base in docker.io/library mirror.gcr.io/library public.ecr.aws/docker/library; do
        docker build -q --build-arg "BASE_REGISTRY=$base" -f "$repo/k8s-agent/Dockerfile" -t "$AGENT_IMAGE" "$repo" >/dev/null && return 0
        echo "agent base image from $base failed" >&2
    done
    return 1
}
retry build_agent_image
kind load docker-image --name "$CLUSTER" "$AGENT_IMAGE" >/dev/null

echo "==> agent mode: the Launchpad side never dials the API server; the agent dials out"
# Pods reach the host through the kind network's IPv4 gateway; the live infrastructure-service binds 0.0.0.0.
HOST_IP="$(docker network inspect kind --format '{{range .IPAM.Config}}{{.Gateway}} {{end}}' | tr ' ' '\n' | grep -E '^[0-9]+\.' | head -1)"
[ -n "$HOST_IP" ] || { echo "FAIL: no IPv4 gateway on the kind docker network" >&2; exit 1; }
agent_ready="$work/byo-agent-ready.json"
agent_done="$work/byo-agent-done"
# The infrastructure-service half serves requests on several threads from the test process. On the
# default in-memory SQLite they share one connection and overlapping transactions fail with "no such
# savepoint"; a file test database gives every thread its own connection.
infra_test_db="$work/infrastructure-agent-lane.sqlite3"
(cd "$repo/deployment-services/infrastructure-service" && LAUNCHPAD_TEST_DB_FILE="$infra_test_db" \
    "${PYTHON:-python3}" -m pytest -q "${PYTEST_GUARD[@]}" -p no:cacheprovider api/tests/test_kind_lane_live_server_db.py) \
    || { echo "FAIL: concurrent requests on the file test database" >&2; exit 1; }
(cd "$repo/deployment-services/infrastructure-service" && env -u LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS LAUNCHPAD_TEST_DB_FILE="$infra_test_db" \
    LAUNCHPAD_BYO_AGENT_LANE=1 LAUNCHPAD_BYO_AGENT_READY_OUT="$agent_ready" LAUNCHPAD_BYO_AGENT_DONE="$agent_done" \
    LAUNCHPAD_KIND_KUBECONFIG="$work/kubeconfig" LAUNCHPAD_AGENT_HOST_IP="$HOST_IP" LAUNCHPAD_AGENT_IMAGE="$AGENT_IMAGE" \
    LAUNCHPAD_BYO_AGENT_REGISTRY="$REGISTRY:5000/$BYO_REPO" LAUNCHPAD_BYO_AGENT_REGISTRY_USERNAME="$REGISTRY_USER" \
    LAUNCHPAD_BYO_AGENT_REGISTRY_PASSWORD="$REGISTRY_PASSWORD" \
    "${PYTHON:-python3}" -m pytest -q "${PYTEST_GUARD[@]}" -p no:cacheprovider api/tests/test_byo_agent_kind_lane.py -rA \
    > "$work/agent-infra.log" 2>&1) &
agent_infra_pid=$!
for _ in $(seq 1 420); do
    [ -s "$agent_ready" ] && break
    kill -0 "$agent_infra_pid" 2>/dev/null || break
    sleep 1
done
if [ ! -s "$agent_ready" ]; then
    cat "$work/agent-infra.log"
    echo "FAIL: agent-mode onboarding did not reach the ready state" >&2
    exit 1
fi
echo "    agent connected; infrastructure-service half is serving the relay"
agent_app_exit=0
(cd "$repo/deployment-services/application-service" && env -u LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS \
    LAUNCHPAD_BYO_AGENT_READY="$agent_ready" LAUNCHPAD_KIND_INGRESS_URL="http://127.0.0.1:$HOST_PORT" \
    LAUNCHPAD_BYO_IMAGE="$REGISTRY:5000/$BYO_REPO" "${PYTHON:-python3}" -m pytest -q "${PYTEST_GUARD[@]}" -p no:cacheprovider \
    api/tests/test_byo_agent_kind_lane.py -rA) || agent_app_exit=$?
: > "$agent_done"
agent_infra_exit=0
wait "$agent_infra_pid" || agent_infra_exit=$?
cat "$work/agent-infra.log"
[ "$agent_app_exit" = 0 ] || { echo "FAIL: application-service agent-mode lane failed" >&2; exit 1; }
[ "$agent_infra_exit" = 0 ] || { echo "FAIL: infrastructure-service agent-mode lane failed" >&2; exit 1; }
echo "    agent mode proven: deploy, roll out, roll back, logs, sleep, wake, delete, teardown and revocation through the agent"

echo "==> agent mode: the customer removal script finishes what the agent could not (namespace, discovery binding)"
agent_infra_id="$("${PYTHON:-python3}" -c 'import json,sys; print(json.load(open(sys.argv[1]))["infra_id"])' "$agent_ready")"
env LAUNCHPAD_NAMESPACE="$(${PYTHON:-python3} -c 'import json,sys; print(json.load(open(sys.argv[1]))["namespace"])' "$agent_ready")" \
    LAUNCHPAD_INFRA_ID="$agent_infra_id" bash "$repo/app_scripts/delete_k8s_service_account.sh" --yes --delete-retained-volumes \
    --timeout 120 --json "$work/agent-certificate.json" > "$work/agent-remove.log" 2>&1 \
    || { cat "$work/agent-remove.log"; echo "FAIL: agent-mode removal did not finish cleanly" >&2; exit 1; }
"${PYTHON:-python3}" - "$work/agent-certificate.json" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
assert report["ok"] is True and report["leftovers"] == [] and report["unchecked_scopes"] == [], report
PY
kubectl get clusterrolebinding launchpad-discovery >/dev/null 2>&1 && { echo "FAIL: agent-mode discovery binding survived" >&2; exit 1; }
echo "    agent-mode cluster: nothing left (namespace, agent, access, discovery binding)"
fi
