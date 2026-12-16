# Connect your own Kubernetes cluster

**Status: Preview. Real clusters are opt-in per deployment (`byo` in `REAL_PROVISIONING_PROVIDERS`).** The onboarding script, the connection check and
the deploy path (deploy, roll out, roll back, logs, delete) run in CI against a real
[kind](https://kind.sigs.k8s.io) cluster using only the access this script grants. They have not
yet been run against a managed cluster (EKS, GKE, AKS, ...) by the Launchpad team.

**Image builds.** On AWS, images are built by a CodeBuild project in your own account. There is
no builder on your side for a bring-your-own cluster yet: on demo deployments builds are
simulated, and outside demo a real build is refused unless the Launchpad operator turns on the
legacy builder, which builds on Launchpad's side and pushes to your registry. Your apps, their
namespace and their images otherwise stay in your cluster and your registry.

## What happens

You run one script anywhere `kubectl` reaches your cluster. It creates one namespace for your
Launchpad apps, a `launchpad-deployer` ServiceAccount with a Role that covers that namespace
only, and a token for it. It sends the API server address, its CA certificate and the token to
Launchpad over HTTPS. Launchpad stores the token encrypted (AES-256-GCM) and never shows it
again: no API response, log line or dashboard page contains it.

Launchpad then checks that it can reach the API server with that token and that the Role allows
what a deploy needs. When the check passes the infrastructure is ready for apps.

Your apps run in **your** cluster, in that namespace, behind **your** ingress controller.

## Before you start

- A cluster whose API server Launchpad can reach over HTTPS from the internet. Launchpad refuses
  private, loopback, link-local and cloud-metadata addresses, so an API server on a private
  network needs a public endpoint (set it with `LAUNCHPAD_API_SERVER`).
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

Optional settings: `LAUNCHPAD_K8S_CONTEXT` (kubectl context, default the current one),
`LAUNCHPAD_NAMESPACE` (default `launchpad`), `LAUNCHPAD_API_SERVER`, `LAUNCHPAD_INGRESS_CLASS`,
and `LAUNCHPAD_INGRESS_NAMESPACE`, the namespace your ingress controller runs in. Each app gets a
default-deny NetworkPolicy that admits only that namespace on the serving port, so on a CNI that
enforces NetworkPolicy the apps are unreachable without it. The script finds it for ingress-nginx,
Traefik, HAProxy and the AKS app-routing add-on; for any other controller it says so and you set it. Run `... | bash -s -- --help` for
the full list.

To see the manifests without applying anything, add `--dry-run`: `... | bash -s -- --dry-run`.
Nothing is created and Launchpad is not contacted.

The script is safe to run again. Each run brings the Role back to exactly the current policy.

## Exactly what is granted

<!-- BEGIN GENERATED: byo-permissions — source: deployment-services/infrastructure-service/api/cloud_providers/byo/policy.json -->
Policy version **1**.

**Role `launchpad-deployer` bound to ServiceAccount `launchpad-deployer`** (namespace scope only; default namespace `launchpad`)

| API group | Resources | Verbs | Why |
|---|---|---|---|
| `apps` | `deployments` | create, delete, get, patch | Run each app as a Deployment, roll it out, roll it back and delete it. |
| `core` | `configmaps`, `services` | create, delete, get, patch | The routing sidecar's config and the Service in front of each app. |
| `networking.k8s.io` | `ingresses` | create, delete, get, patch | Route traffic from your ingress controller to each app and read its public address. |
| `networking.k8s.io` | `networkpolicies` | create, delete, get | Deny ingress by default and admit only each app's serving port; remove an app's policy when it is deleted. |
| `core` | `events`, `pods` | get, list | Explain a failed rollout (pod state and events) and find pods for logs. |
| `core` | `pods/log` | get | Show runtime logs in the dashboard. |

**What Launchpad cannot do**

- Cannot touch any namespace except the one the script created, or create, list or delete namespaces.
- Cannot read, create or change Secrets through the Kubernetes API. A Deployment it creates could mount a Secret of that namespace, which is why the script insists on a new namespace that holds only Launchpad's objects.
- Cannot create Roles, RoleBindings, ClusterRoles or anything else that grants access.
- Cannot exec into pods, port-forward, or read nodes, persistent volumes or cluster-wide resources.
<!-- END GENERATED -->

Each app gets a Deployment (your container plus a small nginx routing sidecar), a Service, an
Ingress at `/<app name>` with your ingress class, a ConfigMap for the sidecar and a NetworkPolicy
that admits only the serving port. The app's public address is read from the Ingress status your
controller publishes.

Launchpad does not create ResourceQuotas or LimitRanges in a cluster you bring: set them on the
namespace yourself if you want a ceiling.

## Refresh the policy

When Launchpad's policy version moves, the dashboard shows a **Refresh policy** command. It runs
the same script with a script API key instead of the one-time token; it re-applies the Role and
reports the new version. It does not send a new token.

## Undo

Remove Launchpad's access and keep your apps running (replace `launchpad` if you chose another
namespace):

```bash
kubectl -n launchpad delete rolebinding,role launchpad-deployer
kubectl -n launchpad delete secret launchpad-deployer-token launchpad-registry --ignore-not-found
kubectl -n launchpad delete serviceaccount launchpad-deployer
```

Deleting the token Secret revokes the token at once. To remove everything Launchpad deployed as
well, delete the namespace: `kubectl delete namespace launchpad`.

## Security notes

- The token reaches Launchpad only in the body of the HTTPS callback. It is never printed and
  never passed on a command line; the script writes it to a mode-0600 temporary file it deletes.
- Launchpad verifies the API server's certificate against the CA the script reported, connects to
  the address it vetted (a later DNS change cannot re-point it), and gives every call a connect
  and read timeout.
- The token can do only what the table above lists, in one namespace. It cannot read Secrets
  through the API, grant itself more access, or see the rest of your cluster. Because it can
  create Deployments, and a Deployment can mount any Secret and run as any ServiceAccount in its
  own namespace, the script refuses a namespace it did not create: keep nothing else in it.
- Launchpad never follows an HTTP redirect from your API server, and refuses a registry or API
  server address that resolves to a private, loopback, link-local or cloud-metadata address.
