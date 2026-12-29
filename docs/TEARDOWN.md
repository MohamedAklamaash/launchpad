# Teardown: deleting every trace of an infrastructure

Goal: after any infrastructure Launchpad creates, the customer (and our own tests) can remove every
billable bit of it, Launchpad's access into the account, and Launchpad's own data about it, on every
provider in the catalog (AWS, Google Cloud, Azure, bring-your-own Kubernetes).

Status: the port, the tag contract, the tag lint and the generic orchestrator exist. AWS still runs
its pre-port Nuke steps (`LegacyNukeTeardown`, `api/services/nuke_worker.py`) until `AwsTeardown`
lands; GCP, Azure and BYO run through the orchestrator once their ports land, and every provider's
demo/mock infrastructures run the simulated port through it today.

## The port

`api/cloud_providers/teardown.py` defines `TeardownPort`. Reach it only through the adapter:

```python
port = adapter_for(infra.cloud_provider).teardown(infra)
```

`CloudProviderAdapter.teardown` returns `SimulatedTeardown` for demo and mock infrastructures and
`UnavailableTeardown` otherwise; a provider overrides it with its real implementation
(`api/cloud_providers/<provider>/teardown*`).

| Method | Does | Mutates |
|---|---|---|
| `inventory(ctx)` | Everything that would be deleted, with cost per day. Dry-run calls only this. | never |
| `destroy(ctx)` | Terraform destroy plus what Terraform does not own (images, log groups, non-empty buckets, snapshots, certificates, DNS records we wrote). | yes |
| `sweep(ctx)` | Finds strays by the tag contract (below) and deletes them, even with Terraform state lost. | yes |
| `verify(ctx)` | Read-only leftover report (`VerifyReport`). | never |
| `revoke_access(ctx)` | Removes Launchpad's access: role/policy/OIDC provider, WIF pool + service account, app registration + role assignments, ServiceAccount/Role/RoleBinding. | yes |
| `verify_access_revoked(ctx)` | Proves the access is gone (e.g. the BYO token now gets 401). Default: ok. | never |
| `steps(ctx)` | Optional named sub-steps `(key, label, fn, resumable)` for live progress. Default: the five phases. | n/a |

Every method takes one `TeardownContext`: `infra`, `options` (`TeardownOptions.retain_snapshots`,
default **False**), `mock`, `emit(resource)` for per-resource progress, `app_artifacts`
(`[{app_id, name, image_repository, tags}]`, filled by the orchestrator from application-service) and
`scope_siblings` (other live infrastructures sharing `adapter.access_scope()`; shared state buckets
and access stay until the last one goes).

Rules every implementation follows:

- **Idempotent and resumable.** A "not found" is success. Any step can be re-run after a crash.
- **No dry-run flag.** Dry-run is the orchestrator calling `inventory()` alone, so `inventory()` must
  be complete and must never mutate.
- **Waiting is `Retryable(message, retry_after=seconds)`.** ENI/NAT/load-balancer drains, CloudFront
  disables: raise it and the orchestrator re-queues the step with backoff.
- **A cloud denial is `AccessRequired`.** The customer must re-run the *Refresh policy* script.
- **Access is revoked only after `verify().ok`.** While anything is left, Launchpad keeps the access
  it needs to retry. Wiping sealed credentials and identity is the orchestrator's last step, after
  `verify_access_revoked`, never part of `revoke_access`.
- **Customer-only removals are `status="manual"`** with the exact commands in `manual_commands`
  (e.g. an AWS role cannot delete itself; a namespace-scoped BYO token cannot delete its namespace).
  An all-manual `revoke_access` means "done, customer step pending", not a failure.

The global kill switch pauses provisioning and deploys; it never blocks teardown.

### Resource and VerifyReport

`Resource(kind, id, name, location, billable, usd_per_day, owner, status, reason, manual_commands, link)`
with `owner` in `terraform | sweep | access | data` and `status` in
`present | deleted | failed | retained | manual`. `to_dict()` also writes `type` (= `kind`) so the
existing Nuke leftover list keeps rendering.

`VerifyReport(leftovers, checked_scopes, unchecked_scopes, checker, checked_at)`: `ok` is true when no
leftover blocks and no scope went unchecked. A `retained` leftover (an opted-in snapshot, a
purge-protected Key Vault, a KMS key pending deletion) does not block, but is listed with its cost.
`checker` is `launchpad` or `customer_script`: `from_dict` stores a report posted by a customer-run
verifier script (the BYO namespace case).

### Snapshots

Default: **no retained snapshots.** Databases are destroyed without a final snapshot and any earlier
final snapshot Launchpad made is deleted. A customer who opts in (`retain_snapshots=True`) keeps
them; they show as `retained` with their cost per day, and the certificate says so.

## Orchestration

`api/services/teardown_orchestrator.py` drives one run, recorded on `NukeRun`:

| Step | Owner | Phase |
|---|---|---|
| `apps` | Launchpad (application-service deletes runtime services and app records) | DESTROYING |
| `custom_domains` | Launchpad | DESTROYING |
| the port's `steps()` (`destroy`, `sweep`, `verify`, `revoke_access`, `verify_access_revoked`) | provider | DESTROYING → ACCESS_REVOKED |
| `purge_data` | Launchpad: sealed credential, provider identity, onboarding token, app mirror rows | ACCESS_REVOKED |
| certificate, rows deleted, `infra.deleted` published | Launchpad | DELETED |

- A resumable step that succeeded is skipped on retry; a retry (`POST .../nuke` again) resumes.
- A step fails when it raises, or returns any `Resource` with `status="failed"`; those become the
  run's leftovers. `Retryable` is retried in the worker (backoff, 30-minute deadline), then the run
  parks as FAILED and can be retried.
- After `verify`, the run stops (FAILED, access kept) while a leftover Launchpad could still remove is
  present. `manual` leftovers only the customer can remove do not stop it; they go on the certificate.
- `NukeRun.resources` holds every resource's latest status (live progress); `NukeRun.report` holds the
  `verify` and `access` reports and, once DELETED, the `certificate` (`nothing_billable_left`,
  `access_removed`, retained and manual items with cost per day, checked scopes, `simulated`).
- Kept on purpose after a run: the NukeRun (it carries the certificate), audit logs, exit-export audit
  rows, and the reserved DNS label (so a deleted app's hostname is never handed to someone else).
- GitHub: Launchpad never writes webhooks or deploy keys to the customer's repositories. A webhook the
  customer added by hand is listed as a `manual` `github:webhook` item with its settings link.

API: `GET /api/infrastructures/{id}/nuke/plan[?retain_snapshots=true]` is the dry run (inventory only,
mutates nothing); `POST /api/infrastructures/{id}/nuke {confirm_name, retain_snapshots}` starts or
resumes a run (refused for a provider with no real teardown, or for `retain_snapshots` where the port
does not support it); `GET /api/infrastructures/{id}/nuke` returns status, phase, steps, resources and
report, and still answers after the infrastructure row is gone.

### Customer-run verifier report

Some leftovers only the customer can remove (a BYO namespace and its Retain volumes, today; an AWS
role cannot delete itself, a GCP WIF pool or Azure app registration needs the customer's identity).
After a completed run the owner calls `POST /api/infrastructures/{id}/nuke/report-token
{origin}`: it mints a run-scoped token (SHA-256 stored, rotates any earlier one, valid 30 days) and
returns the provider's ready-to-run command (`adapter.customer_verify_command`, built from
`customer_verify_context` captured before `purge_data`). The script removes the items, runs its
read-only verifier and posts `{infra_id, report}` with header `X-Launchpad-Report-Token` to
`POST /api/infrastructures/nuke/customer-report` (no JWT). An `ok` report marks the certificate
`access_removed` and `nothing_billable_left`; a failing one is stored beside it.

## Tag contract

`shared/tag_contract.py`. Every resource Launchpad, Terraform or a build it starts creates carries
two tags (labels on GCP and Kubernetes):

| Provider `tag_style` (catalog) | Infra key | Managed key | App key |
|---|---|---|---|
| `colon` (AWS) | `launchpad:infra` | `launchpad:managed` | `launchpad:app` |
| `dash` (GCP, Azure) | `launchpad-infra` | `launchpad-managed` | `launchpad-app` |
| `k8s` (BYO) | `launchpad.dev/infra` | `launchpad.dev/managed` | `launchpad.dev/app` |

`tags_for(provider_id, infra_id, app_id=None)` renders them, `label_selector` gives the Kubernetes
selector, `required_keys` the pair every taggable resource must carry. Never hardcode a key: the
spelling is catalog data (`Provider.tag_style`), and a new provider picks a style there.

## Kill switch

`shared/kill_switch.py` pauses every new provisioning run and deploy platform-wide; teardown,
cleanup and reads keep working.

- On when env `LAUNCHPAD_KILL_SWITCH=1` (optional `LAUNCHPAD_KILL_SWITCH_REASON`) or the Redis key
  `launchpad:kill_switch` is set. infrastructure- and application-service share that Redis database.
- Admin API (infrastructure-service, not routed by the gateway; reach it from the host):
  `GET/POST /api/v1/admin/kill-switch/` with `Authorization: Bearer $PLATFORM_ADMIN_TOKEN`, body
  `{"paused": true, "reason": "...", "by": "..."}` or `{"paused": false}`. 404 until the token is set.
- While paused: creating an infrastructure or database, and every deploy entry point (deploy,
  redeploy, rollback, wake, GitHub webhook), answer 503 `{"code": "platform_paused"}`; the
  provisioning worker leaves queued jobs in the queue and the deploy worker parks queued deploys
  (no retry spent). Running apps are not touched.
- A Redis outage reads as off (an outage must not stop the platform); the env switch is the hard stop.

## Trial mode (TTL)

Off by default. An infrastructure with `expires_at` is deleted automatically, through the normal
deletion run (every trace, certificate included), when that time passes unless someone extends it.

- Per infrastructure: `ttl_hours` (1–720) on create, or `POST /api/infrastructures/{id}/ttl
  {"hours": N}` to set it N hours from now, `{"extend_hours": N}` to add N hours to the time left,
  `{"hours": null}` to turn it off (`DELETE_INFRASTRUCTURE`). On create, omitting `ttl_hours` uses
  the organization default and `ttl_hours: 0` is explicitly off. `expires_at` is on the
  infrastructure payload.
- Per organization: `GET/PUT /api/organizations/ttl-default {"default_ttl_hours": N|null}` sets the
  default for new infrastructures (`DELETE_INFRASTRUCTURE`; `OrgTeardownPolicy`).
- The infrastructure worker sweeps every `TTL_CHECK_INTERVAL_SECONDS` (300): a `ttl_warning` email
  at each of `TTL_WARNING_HOURS` (24,1) before expiry, once each (extending starts them over), then
  `NukeService.begin(..., reason="ttl_expired")`. If an operation is in flight or the provider has no
  real teardown yet, it is retried on the next tick. A failed run is not restarted while a step waits
  on a person (policy refresh, the customer's removal script) and otherwise only after
  `TTL_RETRY_AFTER_HOURS` (6). An infrastructure that never finished onboarding has nothing in the
  cloud: its rows are deleted, as `DELETE` does. The kill switch does not stop any of this.


## Cost hints

`shared/cloud_prices.json` is registry data: the always-on baseline each compute target creates
(NAT, load balancer, control plane, public IPv4...), database prices per class, and app vCPU/GB rates,
as dated list-price estimates (`as_of`). `test_cost_hints.py` fails when a catalog compute target or
database engine has no price.

- Before create: `/capabilities` carries `baseline_cost` per compute target and `usd_per_day` per
  database engine/class, for the wizard's cost line.
- Per infrastructure: `GET /api/infrastructures/{id}/cost-hints` gives the estimate (baseline +
  databases + apps), the `region` and `price_region` it was priced for, the `assumptions`, an `apps`
  list with each application's own estimate, and `idle` (costs money and no deploy for `IDLE_HINT_DAYS`, default 7; 0 turns it
  off). Idle is measured by deploys only: Launchpad does not read request traffic cheaply yet.
- Overview: `GET /api/infrastructures/running-costs` lists everything still running with its cost
  per day; demo infrastructures are listed as simulated and left out of the total.
- Per application (the app page's "Estimated cost", the same call): a managed app (Fargate, pods,
  Cloud Run...) costs its vCPU and GB-hours at the catalog size (0.25 vCPU and 0.5 GB by default) while
  it runs and nothing while sleeping or never deployed; a VM app (`machine_sizes` in the catalog) costs
  its instance, disk and public IPv4 while running and only its disk while stopped (`vm` in the price
  data, one instance per app, no shared host). The state and machine size come from application-service
  (`internal/applications/mirror/`); if it is unreachable every app is assumed to be running. It is an
  estimate for `price_region`, never a bill: the infrastructure page's Costs panel reads the actual spend
  by Launchpad tag from Cost Explorer for owners.
