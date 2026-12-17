# F11: your own (on-prem) Kubernetes cluster, end to end

Owner request (2026-12-16): "make sure the own (on-prem) Kubernetes cluster thing works as well."
Status before this work: bring-your-own Kubernetes (`byo` / `byo_k8s`) is proven on kind in CI for
connect, deploy, roll out, roll back, logs and delete, through one path only: Launchpad dials the
customer's API server. It has no builder, no sleep/wake, no metrics, no databases, and the real
runtime object lacked the `logs`/`metrics`/`sleep`/`wake` methods the services call.

Everything here is proven on kind (CI lane plus runs on the test host) and never on a managed or
real on-prem cluster; the owner has not supplied a kubeconfig. The final report lives in
`scratchpad/lp-byo-e2e-report.md` (not committed) and in the table at the end of this file.

## Two reachability models, one transport

| Mode | `provider_identity.connect_mode` | How Launchpad reaches the API server | When |
|---|---|---|---|
| **direct** (default) | `direct` or absent | Launchpad dials the API server over HTTPS: SSRF guard (`shared/k8s/endpoint.py`: no loopback, link-local, metadata or private address), TLS verified against the CA the script reported, no redirects, connect/read timeouts, the sealed ServiceAccount token | the API server has a public endpoint, or Launchpad reaches it over a VPN / Tailscale / tunnelled address |
| **agent** | `agent` | Nothing dials in. A small Deployment in the Launchpad namespace, running **as the same `launchpad-deployer` ServiceAccount**, long-polls Launchpad over outbound HTTPS, verifies each command's Ed25519 signature, checks it against a path/verb allowlist derived from `policy.json`, runs it against `kubernetes.default.svc` with its projected token and posts the result back | the typical on-prem cluster: private API server, Launchpad runs in the cloud |

Both modes implement one port in infrastructure-service,
`api/cloud_providers/byo/transport.py`: `ClusterTransport.request(method, path, params, body) ->
(status, json)` and `transport_for(infra)`. The connection probe, discovery (lp-disc-providers),
teardown (lp-td-byo) and application-service's deploy path all go through it, so neither mode has
a second vocabulary. application-service reaches an agent-mode cluster through an internal relay
on infrastructure-service that forwards raw Kubernetes REST calls; the `kubernetes` client's
transport is swapped for that relay, so `K8sDeployer`, logs, metrics, sleep and wake run unchanged.

### Agent protocol (security properties)

- **No inbound ports, no stored kubeconfig, no token leaves the cluster.** The agent's identity in
  the cluster is its projected ServiceAccount token; Launchpad holds only a per-cluster *agent
  token* (SHA-256 hash stored, shown to nobody: the script receives it in the callback response and
  writes it into a Secret) and the per-cluster Ed25519 *signing key* (sealed under
  `PROVIDER_CREDENTIAL_ENCRYPTION_KEYS`). The agent holds the matching public key.
- **Signed commands.** Every command carries `{id, infra_id, method, path, query, body_sha256,
  issued_at, expires_at}` and an Ed25519 signature. The agent refuses an unsigned or mis-signed
  command, an expired one (default 60 s), one for another infrastructure, and one whose id it has
  already executed (replay).
- **Allowlist in the agent, independent of RBAC.** Allowed (method, path) pairs are derived from
  `policy.json` rules (namespaced to the agent's own namespace from the downward API) plus
  `/version` and SelfSubjectAccessReview. A stolen agent token can only *receive* commands; a
  stolen signing key can only issue commands the Role already allows; a compromised Launchpad
  cannot reach another namespace or a verb outside the policy.
- **Revocation.** Delete the Secret (or the ServiceAccount, which owns it) in the cluster, or
  *Disconnect* in the dashboard (forgets the hash: the agent's next poll is 401 and it exits).
  Rotation re-runs the script with the API key and `LAUNCHPAD_ROTATE_AGENT_TOKEN=1`.

## Builds: in-cluster BuildKit

BYO had no builder. `api/builds/k8s_buildkit.py` runs a rootless BuildKit Job in the Launchpad
namespace: an init container fetches the build context from a one-shot signed URL on Launchpad
(the source comes from GitHub with the user's sealed token, repackaged with `context_tarball`),
BuildKit builds and pushes to the customer's registry using the existing `launchpad-registry`
pull secret mounted as a file (no Secrets API access needed), build logs are the Job pod's logs.
Optional in-cluster registry (`--in-cluster-registry` in the script) for clusters without one.
Needs `batch/jobs` grants: BYO policy v4.

## Deploy options, databases, UI, docs, proofs

See the PR list below. Policy sequencing: #404 v2 (teardown), lp-disc-providers v3 (discovery
ClusterRole), this work v4 (jobs, metrics.k8s.io reads). One `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF`
bump at the end.

## Owner decisions needed

1. **"No Secrets API" invariant vs env vars as Secrets / sealed registry credentials.** The
   `/security` page promises the Role cannot create or read Secrets. Storing app env vars as
   Kubernetes Secrets, or an in-cluster database password, needs at least write-only
   (`create`/`patch`/`delete`, never `get`/`list`) on `secrets`. Until decided, env vars stay in the
   Deployment spec (as on ECS task definitions) and the agent/registry/database secrets are written
   by the customer-run script, never by Launchpad.
2. **In-cluster databases.** Postgres/Redis as StatefulSets with a PVC are applied by the customer's
   script (admin), not by Launchpad's Role; Launchpad records the connection. Is that acceptable, or
   should Launchpad create them (needs `statefulsets`/`persistentvolumeclaims` create grants)?
3. **A real on-prem cluster run** needs a kubeconfig from the owner.

## PRs (status 2026-12-17, all merged)

| PR | Scope | Proof |
|---|---|---|
| #418 (merged) | Real BYO runtime completeness (logs/metrics/sleep/wake), sleep without an ECS service, reachability diagnosis (DNS / TLS name / CA / firewall / auth / RBAC) with `hints/byo.json`, `transport.py` | unit tests; kind lane calls the runtime's `logs`, `sleep`, `wake` (green) |
| #427 (merged) | Agent protocol: models, signing, agent endpoints, relay, adapter `connect_mode`, script `--agent`, the agent image (`k8s-agent/`), security tests, application-service `AgentAccess`, token rotation via Refresh; kind lane agent half | `k8s-agent/tests`, `test_byo_agent.py`; lane: Launchpad side forbidden to dial, pod dials out, deploy/rollback/logs/sleep/wake/delete through the agent, revocation exits it |
| #432 (merged) | In-cluster BuildKit builder, one-shot context URL, `LAUNCHPAD_REGISTRY_INSECURE`, BYO policy v4 (batch/jobs create, metrics.k8s.io reads) | `test_k8s_buildkit.py`; lane: build the sample app in-cluster, push to the lane registry, deploy the digest |
| #436 (merged) | Dashboard connect-mode picker (generic adapter data), Connection on the infra page, e2e picks agent mode, troubleshooting table | `tsc`/eslint; e2e step (not yet run: demo stack needs disk the test host lacks) |
| #439 (merged) | Deploy options: exposure (ingress / NodePort / LoadBalancer), base domain host, replicas, TCP app probes, URL from the target | unit tests; lane: base-domain host route through ingress-nginx |
| #447 (merged) | Agent lane fix: the live server stops before the test database flush (the agent polls until its namespace is gone) | main's lane green again |
| not started | Databases on BYO | see *Owner decisions*; design below |
| not started | In-cluster registry option (`--in-cluster-registry`), metrics-server in the lane | docs cover mirroring; metrics-server absence is reported honestly |

Stuck-namespace proof: lp-td-byo's lane half (#413). RBAC denial: 403s in the direct half, allowlist refusals in the agent half. Agent-mode teardown (#446) and agent-mode discovery (in #432's lane) are proven on kind too.

Proven on kind in CI: direct and agent connect, probe, deploy, roll out, roll back, logs, sleep, wake, delete, in-cluster build + push + deploy, base-domain host route, discovery and teardown in both modes, revocation. Not run anywhere real: no managed cluster, no on-prem cluster (no kubeconfig from the owner), no Playwright run of the BYO wizard step (the demo stack needs more disk than the test host has).

### Databases on BYO: design, pending the owner

Two shapes, both without Launchpad touching the Secrets API:

1. **Bring your own connection string.** A `Database` row with `instance_class=external`, host/port from the
   form, the password sealed in infrastructure-service (same envelope as the registry credential), handed to
   application-service through the runtime broker at deploy time and placed in the Deployment env like app
   envs are today (so it is as visible as any app env: to whoever may read Deployments in the namespace).
   Frontend: a connection-string form instead of engine/size pickers for `byo`. No cluster objects.
2. **In-cluster Postgres/Redis.** Applied by the customer's script (`--database postgres:<name>`): a
   StatefulSet, a Service and a PVC from vetted manifests, with a generated password written to a Secret
   `launchpad-db-<name>` by the admin's kubectl. Launchpad records host/port and the Secret *name*; the app
   Deployment consumes it through `secretKeyRef` (a pod may mount Secrets without Launchpad reading them).
   Backups are the customer's (the docs would say so). Needs the Role to patch Deployments only (already granted).

Either needs the owner to pick, since both widen what "database" means for a provider with no managed service.
