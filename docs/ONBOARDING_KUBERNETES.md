# Connect your own Kubernetes cluster

**Status: GA. Real clusters are opt-in per deployment (`byo` in `REAL_PROVISIONING_PROVIDERS`).** Agent mode
(the cluster dials out; Launchpad never reaches your API server) was run end to end on a real cluster on
2026-12-28: connect, in-cluster build, deploy, URL, logs, redeploy, rollback, delete, Delete everything and the
customer verifier certificate. Direct mode (Launchpad dials a public API server) is proven on a real
[kind](https://kind.sigs.k8s.io) cluster in CI only, using only the access this script grants; the onboarding
script, the connection check and the deploy path (deploy, roll out, roll back, logs, delete) run there on every CI run.

**Image builds run inside your cluster.** Each deploy runs one rootless BuildKit Job in the
Launchpad namespace: it fetches the build context from Launchpad over a single-use URL (the source
comes from GitHub with your sealed token), builds your Dockerfile and pushes the image to the
registry you named, using the same pull secret as a push credential (mounted as a file, so Launchpad
still needs no Secrets API access). Build logs are the Job pod's logs, shown in the dashboard like
any other build. Nothing is built on Launchpad's side. See *Builds* below.

## What happens

You run one script anywhere `kubectl` reaches your cluster. It creates one namespace for your
Launchpad apps, a `launchpad-deployer` ServiceAccount with a Role that covers that namespace
only, and a token for it. It sends the API server address, its CA certificate and the token to
Launchpad over HTTPS. Launchpad stores the token encrypted (AES-256-GCM) and never shows it
again: no API response, log line or dashboard page contains it.

Launchpad then checks that it can reach the API server with that token and that the Role allows
what a deploy needs. When the check passes the infrastructure is ready for apps.

Your apps run in **your** cluster, in that namespace, behind **your** ingress controller.

## What the dashboard can see

Once the cluster is connected, the dashboard shows what is in Launchpad's namespace: workloads,
services, ingresses, volume claims and pods, each marked as deployed by Launchpad or not. The
token sees only that namespace, so by default the rest of your cluster is invisible to Launchpad
and the dashboard says so ("no access", with the grant that would allow it).

To let the dashboard list the whole cluster, read only, run the script with `--discovery`. It
creates a `launchpad-discovery` ClusterRole bound to the same ServiceAccount with `get` and
`list` on nodes, namespaces, workloads, services, ingresses, volumes and storage classes, and
nothing else: no Secrets, no ConfigMaps, no exec, no logs outside the namespace. The exact rules
are under *Exactly what is granted*. Workload definitions include environment variables; Launchpad
keeps only name, replicas, images and status and discards the rest. A later run keeps your choice;
`--no-discovery` deletes the ClusterRole and its binding again. Launchpad never assumes the
ClusterRole exists: it checks what it may read before every inventory.

## Two ways to connect: is your API server reachable from the internet?

| | **Direct** (default) | **Agent** (`--agent`) |
|---|---|---|
| Who connects to whom | Launchpad dials your API server over HTTPS | A small Deployment in your Launchpad namespace dials **out** to Launchpad over HTTPS; nothing dials in |
| Your API server must be | reachable from the internet (public endpoint, VPN or tunnel address Launchpad can reach), with a certificate valid for that address | reachable from inside the cluster only (`kubernetes.default.svc`), as every cluster already is |
| What leaves the cluster | the `launchpad-deployer` ServiceAccount token, once, in the HTTPS callback; stored encrypted | nothing: the agent uses its own projected ServiceAccount token inside the cluster |
| Inbound firewall rule | yes, for Launchpad's address on the API server port | none |
| Typical for | managed clusters with a public endpoint, clusters you expose on purpose | on-prem and private clusters, home labs, air-gapped-but-egress-allowed networks |

Both modes grant Launchpad exactly the same Role (below) in the same namespace, and both run the
same deploy, roll-back, logs, sleep and metrics code; the only difference is the transport. The
dashboard asks *"Is your cluster reachable from the internet?"* and sets `LAUNCHPAD_CONNECT_MODE`
in the command it gives you.

### Agent mode in one paragraph

The script creates the namespace, ServiceAccount, Role and RoleBinding as in direct mode, but no
token Secret. It reports the namespace to Launchpad, and Launchpad's reply carries three things
once: an *agent token* (Launchpad keeps only its hash), an Ed25519 *public key*, and the agent
image to run. The script writes the token into the Secret `launchpad-agent-token`, the public key
and the Role's rules into the ConfigMap `launchpad-agent`, and applies the Deployment
`launchpad-agent`, which runs **as the `launchpad-deployer` ServiceAccount**. The agent polls
Launchpad; each command it receives is a Kubernetes REST call signed by Launchpad with the
matching private key (sealed in Launchpad's database). The agent refuses a command that is
unsigned, mis-signed, expired, replayed, for another infrastructure, for another namespace, or for a
verb the Role does not grant, *before* it reaches your API server. All three agent objects are owned
by the ServiceAccount: deleting the ServiceAccount, or just the token Secret, stops the agent and
revokes everything at once; *Disconnect* in the dashboard forgets the token on Launchpad's side, and
the agent's next poll is refused and it exits. The agent opens no port and stores no kubeconfig.

Egress the agent needs: HTTPS to the Launchpad API address shown in the dashboard (the one the
callback URL belongs to), and the in-cluster API server. If your egress proxy inspects TLS, add Launchpad's
host to its passthrough list. The image is `mohamedaklamaash/launchpad-k8s-agent` on Docker Hub; to
run it from your own registry, mirror it and set `LAUNCHPAD_AGENT_IMAGE` when you run the script.

## Before you start

- **Direct mode:** a cluster whose API server Launchpad can reach over HTTPS from the internet.
  Launchpad refuses private, loopback, link-local and cloud-metadata addresses, so an API server on
  a private network needs a public endpoint (set it with `LAUNCHPAD_API_SERVER`), or use agent mode.
- **Agent mode:** outbound HTTPS from your cluster to Launchpad. Nothing else.
- An ingress controller with an IngressClass (the script uses the cluster's default class unless
  you set `LAUNCHPAD_INGRESS_CLASS`).
- A container registry your cluster can pull from and Launchpad can push to, for example
  `ghcr.io/acme/launchpad`, with a user or token that has push and pull access.
- `kubectl` signed in as a cluster admin (the script creates a namespace, a Role and a RoleBinding).
- The command from the dashboard: **New infrastructure → Your Kubernetes cluster → name it →
  Copy command**. It is pre-filled with the infrastructure id, the cluster name, a one-time token
  and the callback address.

## Run it

```bash
export LAUNCHPAD_INFRA_ID=<infrastructure id>
export LAUNCHPAD_CLUSTER_ID=<the cluster name you typed>
export LAUNCHPAD_COMPUTE_TYPE=byo_k8s
export LAUNCHPAD_CALLBACK_URL=https://<launchpad>/api/infrastructures/onboarding/callback
export LAUNCHPAD_ONBOARDING_TOKEN=<one-time token>
export LAUNCHPAD_REGISTRY=ghcr.io/acme/launchpad          # your registry path
export LAUNCHPAD_REGISTRY_USERNAME=<registry user>      # the script asks for the password
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned ref>/app_scripts/create_k8s_service_account.sh | bash
```

For a cluster that is not reachable from the internet, add `--agent` (`... | bash -s -- --agent`)
or export `LAUNCHPAD_CONNECT_MODE=agent`; the dashboard's command already includes it when you
pick that option. Then watch the agent start: `kubectl -n launchpad get pods -l app.kubernetes.io/name=launchpad-agent`.

Optional settings: `LAUNCHPAD_K8S_CONTEXT` (kubectl context, default the current one),
`LAUNCHPAD_NAMESPACE` (default `launchpad`), `LAUNCHPAD_API_SERVER` (direct mode), `LAUNCHPAD_INGRESS_CLASS`,
and `LAUNCHPAD_INGRESS_NAMESPACE`, the namespace your ingress controller runs in. Each app gets a
default-deny NetworkPolicy that admits only that namespace on the serving port, so on a CNI that
enforces NetworkPolicy the apps are unreachable without it. The script finds it for ingress-nginx,
Traefik, HAProxy, Contour and the AKS app-routing add-on by looking up the controller's pods by their
well-known label anywhere in the cluster (k3s runs Traefik in `kube-system`), falling back to the
chart's usual namespace; for any other controller it says so and you set it. Run `... | bash -s -- --help` for
the full list.

To see the manifests without applying anything, add `--dry-run`: `... | bash -s -- --dry-run`.
Nothing is created and Launchpad is not contacted.

The script is safe to run again. Each run brings the Role back to exactly the current policy.

## Exactly what is granted

<!-- BEGIN GENERATED: byo-permissions — source: deployment-services/infrastructure-service/api/cloud_providers/byo/policy.json -->
Policy version **4**.

**Role `launchpad-deployer` bound to ServiceAccount `launchpad-deployer`** (namespace scope only; default namespace `launchpad`)

| API group | Resources | Verbs | Why |
|---|---|---|---|
| `apps` | `deployments` | create, delete, get, list, patch | Run each app as a Deployment, roll it out, roll it back and delete it; list them to tear the namespace down. |
| `core` | `configmaps`, `services` | create, delete, get, list, patch | The routing sidecar's config and the Service in front of each app; listed at teardown so a LoadBalancer Service (and its cloud IP) is never left behind. |
| `networking.k8s.io` | `ingresses` | create, delete, get, list, patch | Route traffic from your ingress controller to each app and read its public address. |
| `networking.k8s.io` | `networkpolicies` | create, delete, get, list | Deny ingress by default and admit only each app's serving port; remove an app's policy when it is deleted. |
| `core` | `events`, `pods` | get, list | Explain a failed rollout (pod state and events) and find pods for logs; wait for pods to stop at teardown. |
| `core` | `pods/log` | get | Show runtime logs in the dashboard. |
| `core` | `persistentvolumeclaims` | delete, get, list | Teardown only: delete volume claims in the namespace so their volumes are released, and report which volume each one was bound to. |
| `apps` | `daemonsets`, `statefulsets` | delete, get, list | Teardown only: delete any workload left in the namespace. |
| `autoscaling` | `horizontalpodautoscalers` | delete, get, list | Teardown only: delete autoscalers left in the namespace. |
| `batch` | `cronjobs`, `jobs` | create, delete, get, list | Build images inside your cluster: a rootless BuildKit Job per build, read while it runs, removed afterwards; teardown also removes CronJobs and Jobs left in the namespace. |
| `core` | `serviceaccounts` (only `launchpad-deployer`) | delete | Teardown only: revoke Launchpad's own access. Deleting the launchpad-deployer ServiceAccount also removes the Role, RoleBinding, token and pull secret it owns. |
| `metrics.k8s.io` | `pods` | get, list | Show CPU and memory of each app's pods in the dashboard when your cluster runs metrics-server. |

**Optional ClusterRole `launchpad-discovery`, bound to the same ServiceAccount only when you run the script with `--discovery`** (read only: get and list; `--no-discovery` removes it)

| API group | Resources | Verbs | Why |
|---|---|---|---|
| `core` | `nodes` | get, list | Node count, Kubernetes version and capacity of the cluster. |
| `core` | `namespaces` | get, list | The namespaces that exist, so the inventory can say what else runs in the cluster. |
| `apps` | `daemonsets`, `deployments`, `statefulsets` | get, list | Workloads in every namespace: name, replicas, images and rollout status (environment variables are discarded). |
| `core` | `services` | get, list | Services in every namespace, including LoadBalancer services and their addresses. |
| `networking.k8s.io` | `ingressclasses`, `ingresses` | get, list | Ingresses and their hosts in every namespace, and the ingress classes installed. |
| `core` | `persistentvolumeclaims`, `persistentvolumes` | get, list | Volumes and claims: size, storage class and what they are bound to. |
| `storage.k8s.io` | `storageclasses` | get, list | The storage classes available. |

**What the dashboard's inventory reads** (list and get calls only; nothing is created or changed)

| Inventory | API calls | Grant it relies on | Discarded from the response |
|---|---|---|---|
| Cluster (version, nodes) | `GET /version`, `GET /api/v1/nodes` | `launchpad-discovery ClusterRole (nodes)` | `status.images`, `metadata.annotations` |
| Namespaces | `GET /api/v1/namespaces` | `launchpad-discovery ClusterRole (namespaces)` | `metadata.annotations` |
| Workloads | `GET /apis/apps/v1/namespaces/{namespace}/deployments`, `GET /apis/apps/v1/deployments (cluster-wide, optional)`, `GET .../statefulsets`, `GET .../daemonsets` | `Role launchpad-deployer (own namespace); ClusterRole (cluster-wide)` | `spec.template.spec.containers.env`, `spec.template.spec.volumes`, `metadata.annotations` |
| Services and ingresses | `GET /api/v1/namespaces/{namespace}/services`, `GET /apis/networking.k8s.io/v1/namespaces/{namespace}/ingresses`, `cluster-wide forms (optional)` | `Role launchpad-deployer (own namespace); ClusterRole (cluster-wide)` | `metadata.annotations` |
| Volumes | `GET /api/v1/namespaces/{namespace}/persistentvolumeclaims`, `GET /api/v1/persistentvolumes (optional)` | `Role launchpad-deployer (own namespace); ClusterRole (cluster-wide)` | `metadata.annotations` |

**What Launchpad cannot do**

- Cannot touch any namespace except the one the script created, or create, list or delete namespaces.
- Cannot read, create or change Secrets through the Kubernetes API. A Deployment it creates could mount a Secret of that namespace, which is why the script insists on a new namespace that holds only Launchpad's objects.
- Cannot create or change Roles, RoleBindings, ClusterRoles or anything else that grants access. It can delete only its own ServiceAccount, by name, which removes its own access.
- Cannot exec into pods or port-forward. Without the optional --discovery ClusterRole it cannot read nodes, persistent volumes or anything outside its namespace; with it, it can list (never change) nodes, namespaces, workloads, services, ingresses, volumes and storage classes cluster-wide, and still no Secrets or ConfigMaps.
<!-- END GENERATED -->

Each app gets a Deployment (your container plus a small nginx routing sidecar), a Service, an
Ingress at `/<app name>` with your ingress class, a ConfigMap for the sidecar and a NetworkPolicy
that admits only the serving port. The app's public address is read from the Ingress status your
controller publishes.

Launchpad does not create ResourceQuotas or LimitRanges in a cluster you bring: set them on the
namespace yourself if you want a ceiling.

## How apps are reached (`LAUNCHPAD_EXPOSURE`)

| Setting | What each app gets | Its URL | When |
|---|---|---|---|
| `ingress` (default) | a ClusterIP Service and an Ingress at `/<app>` with your ingress class | `http://<ingress address>/<app>` from the Ingress status | you run an ingress controller (nginx, Traefik, Contour, HAProxy, ...) |
| `ingress` + `LAUNCHPAD_BASE_DOMAIN=apps.example.com` | the same, plus a host rule `<app>.apps.example.com` | `http://<app>.apps.example.com/` | a wildcard DNS record points at your ingress controller |
| `nodeport` | a NodePort Service, no Ingress | `http://<node address>:<port>/<app>` (the script records a node address; override with `LAUNCHPAD_NODE_ADDRESS`) | no ingress controller, a small cluster you reach directly |
| `loadbalancer` | a LoadBalancer Service, no Ingress | `http://<address the cluster gave>/<app>` | MetalLB or a cloud load balancer hands out addresses |

Replicas follow the app's instance count; each app container gets TCP readiness and liveness
probes on its port. TLS is yours: terminate it at your ingress controller or load balancer.

## Builds

Images are built by a Job in your namespace, so your cluster needs:

- outbound access to pull the two build images once: `moby/buildkit:<version>-rootless` and
  `busybox` (set `BUILDKIT_IMAGE` / `BUILD_FETCH_IMAGE` on Launchpad to mirrors if your nodes cannot
  reach Docker Hub), plus whatever base images your Dockerfiles use;
- outbound HTTPS to Launchpad from pods (the init container fetches the build context);
- a registry your nodes can pull from and the Job can push to. A plain-HTTP registry (a lab or
  in-cluster registry your nodes already trust) works with `LAUNCHPAD_REGISTRY_INSECURE=1` when you
  run the connect script;
- user namespaces for the rootless builder. The build container runs as uid 1000 with the default
  capability set (the setuid `newuidmap` helper needs it) and no seccomp profile (Pod Security
  *baseline* forbids `Unconfined`), which works on clusters with the default kubelet settings. If your kubelet enables `seccompDefault`, or a cluster policy forces the `RuntimeDefault`
  profile, the build fails at `unshare`; allow the Launchpad namespace to run without a forced
  profile.
- **nodes without AppArmor, for now.** On AppArmor hosts (Ubuntu nodes: AKS's default pools, GKE
  Ubuntu images, k3s on Ubuntu) containerd applies its default profile to every container, and that
  profile denies the mount-propagation change rootless BuildKit makes first. The build Job fails in
  its first second with `rootlesskit: failed to share mount point: /: permission denied`, and the
  dashboard says so. The only profile that works is `Unconfined`, which the Pod Security *baseline*
  level Launchpad sets on its namespace forbids, so in-cluster builds are not yet available on
  AppArmor nodes: schedule the Launchpad namespace on a pool without AppArmor (Amazon Linux,
  Flatcar, Bottlerocket), or build elsewhere and point your Dockerfile's `FROM` at your registry.
  Deploys, logs, roll-backs and teardown are unaffected. Verified on k3s on Ubuntu 24.04 (the run
  report on branch `lp-byo-direct`). The connect script says so up front: its summary's
  *In-cluster builds* line names the AppArmor node image it saw (Ubuntu, Debian, SUSE) instead of
  letting the first build fail.

Air-gapped clusters: builds need the context download and base-image pulls, so they cannot run
fully offline. Mirror the build images and your base images into a registry the cluster reaches,
and allow pods to reach Launchpad; or build elsewhere and point your Dockerfile's `FROM` at the
mirror.

## Refresh the policy

When Launchpad's policy version moves, the dashboard shows a **Refresh policy** command. It runs
the same script with a script API key instead of the one-time token; it re-applies the Role and
reports the new version. It does not send a new token.

## Rotate the agent token (agent mode)

Run the **Refresh Role** command with `LAUNCHPAD_ROTATE_AGENT_TOKEN=1`. Launchpad mints a new agent
token and signing key, the script installs them and the agent restarts with the new token; the old
one stops working the moment Launchpad answers. Nothing is printed.

## Reconnect: a revoked token, a new registry, another ingress namespace

Connecting is repeatable. On the infrastructure page, under your cluster's connection panel, choose
**Reconnect > Show setup command**: Launchpad issues a fresh single-use onboarding token and shows the
same command, with the variables you set the first time editable. Run it on the **same cluster**
(the script re-applies the namespace objects, issues a new ServiceAccount token and posts it); the
callback replaces the stored token, registry credential, ingress namespace and the rest of the
identity in place, then the connection check runs again. Apps, deployments and policies are untouched.

Use it when the dashboard reports *rejected the Launchpad ServiceAccount token (HTTP 401)*, *This
cluster has no container registry*, or when app URLs answer 502 because the ingress controller's
namespace was wrong (`LAUNCHPAD_INGRESS_NAMESPACE`). The callback refuses a different cluster (the
`kube-system` namespace UID is the cluster's identity): a rebuilt cluster is a new infrastructure.
Tokens stay single-use and stored hashed; a reissue invalidates the previous unused one.

## Undo

**From the dashboard (Delete everything).** Launchpad empties its namespace with its own token:
- LoadBalancer Services go first, so their address is released.
- Then apps, jobs, autoscalers, network policies and ConfigMaps.
- Volume claims go last.

It then deletes the image tags it pushed to your registry. A registry that refuses deletes over its
API is listed with a `crane delete` command instead.

Last, it revokes its own access by deleting the `launchpad-deployer` ServiceAccount, and checks that
your API server now rejects the token (HTTP 401).

Two things it cannot do with a namespace-scoped token come back as steps for you, with the exact
command: deleting the namespace itself, and volumes whose reclaim policy is `Retain`. The script
below does both, and its `--verify --json` report is the "Nothing left" certificate.


**Remove Launchpad completely** (apps, volumes, load balancers and Launchpad's access), then
check that nothing is left:

```bash
curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned ref>/app_scripts/delete_k8s_service_account.sh -o delete_k8s_service_account.sh
LAUNCHPAD_INFRA_ID=<infrastructure id> bash delete_k8s_service_account.sh --dry-run   # what would go
LAUNCHPAD_INFRA_ID=<infrastructure id> bash delete_k8s_service_account.sh             # asks you to type the namespace
LAUNCHPAD_INFRA_ID=<infrastructure id> bash delete_k8s_service_account.sh --verify    # read-only leftover report
```

The script:

- refuses a namespace that `create_k8s_service_account.sh` did not create (or that belongs to another infrastructure);
- deletes LoadBalancer Services first, so their cloud or MetalLB address is released;
- then deletes the namespace with everything in it;
- asks about each volume whose reclaim policy is `Retain` and that was bound to a claim there. Such a volume outlives the namespace and keeps costing money. On yes it is switched to `Delete`, so your storage driver removes the disk behind it as well;
- deletes cluster-wide objects labelled `launchpad.dev/infra=<id>`.

If the namespace is stuck terminating, the script never removes finalizers itself. It names the objects holding the namespace and prints the exact commands, then exits 3.

`--verify` changes nothing. It lists what is left, with a rough cost per day, and exits:

| Exit | Meaning |
|---|---|
| 0 | nothing billable is left |
| 2 | something billable is left |
| 3 | the check was incomplete |

`--json FILE` writes the same report as the certificate Launchpad stores. Run `bash delete_k8s_service_account.sh --help` for every option.

**Remove only Launchpad's access** and keep your apps running: `bash delete_k8s_service_account.sh --keep-apps`,
or by hand (replace `launchpad` if you chose another namespace):

```bash
kubectl -n launchpad delete serviceaccount launchpad-deployer
```

The Role, RoleBinding, token Secret and registry pull secret are owned by the
`launchpad-deployer` ServiceAccount (Kubernetes `ownerReferences`), so deleting it removes all of
Launchpad's access at once and revokes the token. Every object the script creates is labelled
`launchpad.dev/managed=true` and `launchpad.dev/infra=<infrastructure id>`. Clusters connected with
policy version 1 have no owner references yet: the removal script also deletes those objects by
name, or run the **Refresh policy** command once.

If you ran the script with `--discovery`, the cluster-wide read access is cluster-scoped and
cannot be owned by the ServiceAccount, so remove it by name as well (the removal script does this
too):

```bash
kubectl delete clusterrolebinding,clusterrole launchpad-discovery
```

## When the connection check fails: what the dashboard tells you

The infrastructure page names the layer that failed and the next step (the same text the API
returns as `failure_hint`). The table maps each message to its cause and fix.

| Message on the infrastructure page | Layer | Cause | Fix |
|---|---|---|---|
| *API server address was refused: server host does not resolve* | DNS | The name in your kubeconfig only resolves on your network | `LAUNCHPAD_API_SERVER=https://<public name or IP>:6443`, or use agent mode |
| *API server address was refused: … private or loopback address* | Network | The API server has a private address; Launchpad runs outside your network and refuses to dial it | Agent mode (nothing dials in), or a public endpoint |
| *certificate is not issued for the host name Launchpad was given* | TLS name | The certificate does not list the address you gave | Use a name from the certificate (`openssl s_client -connect host:6443` shows them), or re-issue the API server certificate with that SAN |
| *certificate did not verify against the CA the onboarding script reported* | TLS CA | A proxy or load balancer terminates TLS with its own certificate | Point `LAUNCHPAD_API_SERVER` at a passthrough (TCP) address, or give the script a kubeconfig whose CA is the proxy's |
| *refused the connection on that address and port* | Firewall / port | Nothing listens there, or the port is rejected | Check the port (6443 or 443) and the firewall rule for Launchpad's address |
| *did not answer over HTTPS within the timeout* | Firewall / route | Packets are dropped, or the address is not routable from the internet | Open the port to Launchpad's address, or use agent mode |
| *rejected the Launchpad ServiceAccount token (HTTP 401)* | Authentication | The ServiceAccount or its token Secret was deleted, or the cluster was rebuilt | Reconnect (below): *Reconnect > Show setup command* on the infrastructure page, run on the same cluster. A rebuilt cluster is a new infrastructure |
| *refused it (HTTP 403)* | Authorization | The Role or RoleBinding is gone | *Refresh Role* command |
| *The Launchpad Role in namespace … is missing: …* | RBAC | The Role was edited or is from an older policy | *Refresh Role* command |
| *The Launchpad agent in your cluster has not checked in* | Agent | The agent pod is not running, or cannot reach Launchpad | `kubectl -n launchpad get pods -l app.kubernetes.io/name=launchpad-agent`, then `kubectl -n launchpad logs deploy/launchpad-agent`; allow outbound HTTPS to Launchpad |
| *The Launchpad agent did not connect within the wait* | Agent | The connect command finished but the Deployment never came up (image pull, egress) | Fix the pod (`kubectl describe pod`), then click *Reprovision* |
| *The Launchpad agent … refused a command* | Agent allowlist | Launchpad asked for something outside the Role (should not happen; a bug report is welcome) | Nothing to do on your side; the command was never run |
| *This cluster has no container registry* | Builds | Connected without `LAUNCHPAD_REGISTRY` | Reconnect (below) with the registry variables |

Everything else: `kubectl -n launchpad get events --sort-by=.lastTimestamp` on your side, and the
provisioning log on the infrastructure page on Launchpad's side.

## Security notes

- The token reaches Launchpad only in the body of the HTTPS callback. It is never printed and
  never passed on a command line; the script writes it to a mode-0600 temporary file it deletes.
- Launchpad verifies the API server's certificate against the CA the script reported, connects to
  the address it vetted (a later DNS change cannot re-point it), and gives every call a connect
  and read timeout.
- The token can do only what the table above lists, in one namespace (plus, if you chose
  `--discovery`, the read-only cluster-wide list and get calls of the second table). It cannot read
  Secrets through the API, grant itself more access, or change anything outside its namespace. Because it can
  create Deployments, and a Deployment can mount any Secret and run as any ServiceAccount in its
  own namespace, the script refuses a namespace it did not create: keep nothing else in it.
- Launchpad never follows an HTTP redirect from your API server, and refuses a registry or API
  server address that resolves to a private, loopback, link-local or cloud-metadata address.
