# Discovery: what already exists in a connected account

**Status:** port, model, API, snapshot cache and the AWS adapter (real reads and the demo
inventory) are on `main`; the AWS policy grants (v15) and the dashboard page follow (lp-disc-core).
GCP, Azure and BYO adapters: lp-disc-providers. No Preview provider's discovery has run against a
real account.

Launchpad deploys into a customer's own account. Discovery is the read-only half of being
that account's single pane: once an account is connected, and before anything is provisioned,
the dashboard lists the Kubernetes clusters, container services, databases and load balancers
that are already there, says which of them Launchpad manages, and links each to the cloud
console. Nothing is created, changed or read beyond list/describe calls.

## The port

`deployment-services/infrastructure-service/api/cloud_providers/discovery.py` holds the
contract; one `DiscoveryPort` per provider lives under `api/cloud_providers/<provider>/` and is
returned by the adapter's `discovery_port()` (`adapters/base.py`; `None` = not yet). The
registry's `discovery_providers()` lists the providers that have one.

```python
class DiscoveryPort:
    provider_id: str
    def section_labels(self) -> dict            # {category: provider wording}, e.g. "Containers (ECS)"
    def required_actions(self) -> tuple          # every read action the port can issue
    def actions_for(self, category) -> tuple     # the subset one section needs (shown when denied)
    def discover(self, infra, credentials, scope) -> Inventory
    def demo_inventory(self, infra, scope) -> Inventory
```

- The **service** authenticates. It calls `adapter.discovery_credentials(infra)` (default: the
  same short-lived session `provisioning_credentials` uses) and passes the dict to `discover`.
  The port never stores, logs or returns it.
- `scope.regions` is the complete set of regions to scan: `adapter.discovery_regions(infra)`
  (the infrastructure's own region) plus the ones the user picked. Never a provider's whole
  region list. `scope.categories` can narrow the run; `scope.remaining_seconds()` is the time
  budget and `scope.max_items_per_section` the row cap (set `Section.truncated`).
- Demo deployments and `is_mock` infrastructures call `demo_inventory`: deterministic rows
  derived from hashes of the full infrastructure id (never a UUID prefix), with
  `Inventory.simulated = True`. The dashboard labels them as simulated.

## The model

| Type | Fields |
|---|---|
| `DiscoveryScope` | `regions`, `categories` (default all four), `timeout_seconds`, `max_items_per_section` |
| `InventoryItem` | `id` (provider-native: ARN, resource id, `namespace/name`), `kind`, `category`, `name`, `region`, `status`, `version`, `created_at` (ISO-8601), `launchpad_managed`, `launchpad_infra_id`, `console_url`, `counts` (ints: `nodes`, `node_groups`, `services`, `tasks`, `pods`), `attributes` (strings: `engine`, `instance_class`, `scheme`, `lb_type`, `mode`), `est_monthly_usd`, `cost_note`, `access` (`full` or `limited`) |
| `SectionAccess` | `category`, `status` (`ok`, `denied`, `error`, `timeout`, `unsupported`), `region`, `actions`, `message` |
| `Section` | `category`, `label`, `items`, `access`, `truncated` |
| `Inventory` | `provider`, `account_id`, `regions_scanned`, `sections` (one per category), `fetched_at`, `simulated`, `partial` |

Categories: `kubernetes`, `containers`, `databases`, `load_balancers`. Each maps to one
dashboard section; a provider puts its own services behind them (EKS / ECS / RDS, DocumentDB,
ElastiCache / ELBv2; GKE / Cloud Run / Cloud SQL, Memorystore / forwarding rules; AKS /
Container Apps / Azure Database, Cache / Azure Load Balancer, Application Gateway; BYO:
the cluster itself with its namespaces, workloads, nothing for the other two).

`kind` is spelled like the teardown catalog's resource kinds (`eks:cluster`, `ecs:cluster`,
`rds:db`, `elasticloadbalancing:loadbalancer`, `gke:cluster`, `k8s:namespace`), so labels
and per-day prices (`aws/teardown/resources.json`, `usd_per_day`) can be shared with it.
Discovery does not reuse the teardown `Resource` type itself: that one carries teardown state
(owner, deleted/retained, manual commands) that an inventory row never has.

`launchpad_managed` comes from the provider's tag or label contract (`shared/tag_contract.py`
once it lands; today AWS reads `launchpad:infra` / `ManagedBy=launchpad`), with the
infrastructure id in `launchpad_infra_id` when the tag carries one.

## Rules

- **Read-only.** Only the actions in `required_actions()`, all list/describe/get. They are
  granted through the provider's versioned `policy.json` (AWS: `aws/iam_policy/policy.json`;
  others: `<provider>/policy.json`), so the Refresh policy flow delivers them and the
  dashboard can show exactly which actions Launchpad uses.
- **No secrets.** No credential, kubeconfig, connection string, secret value or environment
  variable is read or returned. `InventoryItem` refuses attribute keys that look like one.
- **No access is data.** A refused read becomes a `SectionAccess(status="denied",
  actions=...)` on that section, in that region; the other sections still fill. The dashboard
  renders "no access to X" with the actions to grant, never an error page. A listed resource
  whose describe call was refused is kept with `access="limited"`.
- **Bounded.** Per-region parallelism is the port's, but it stops at the scope's deadline and
  row cap, with short client timeouts and bounded retries. A region that times out gets
  `SectionAccess(status="timeout")`.
- **Generic everywhere else.** Service, API, cache and UI read the inventory only; no
  `if provider == ...` outside `api/cloud_providers/` (`test_cloud_provider_ports.py`).

## API

`GET /api/infrastructures/<id>/inventory/` (gateway; service route `infrastructure-inventory`),
for every organization role (`Capability.VIEW`), tenant-isolated like every other infrastructure
route (a foreign id is a 404).

| Query | Meaning |
|---|---|
| `cached=1` | Serve the fresh snapshot or answer 204 Not Modified-style (no body); never reads the account. The infrastructure card uses it. |
| `refresh=1` | Read the account again instead of serving the snapshot. Own per-user budget (`RATE_BUDGET_DISCOVERY_REFRESH_*`); a 429 carries `code: refresh_too_soon` and `Retry-After`. |
| `regions=a,b` | Extra regions from the provider's catalog, added to the infrastructure's own; at most `DISCOVERY_MAX_REGIONS` in total. Each region set has its own snapshot. |
| `category`, `region`, `managed=true|false`, `q` | Filters over the cached rows. |
| `page`, `page_size` (max 200) | Pagination over the filtered rows. The cloud is never read per page. |

Response: `provider`, `account_id`, `regions_scanned`, `default_regions`, `available_regions`,
`fetched_at`, `cached`, `ttl_seconds`, `simulated`, `partial`, `summary` (count per category),
`sections` (label, count, `access` rows, `denied`, the `actions` that section needs),
`read_actions` (everything the port can call), `denied_actions`, `filters`, `page`, `items`.

Errors: 409 `infrastructure_not_connected` (not onboarded yet, or a demo infrastructure on a
production deployment), 409 `discovery_unavailable` (the provider has no port), 502
`discovery_failed` (the session could not be opened or the account could not be read at all;
nothing is cached), 400 for a bad filter or region.

`GET /api/infrastructures/inventory-summary/` returns counts across the caller's organization
from cached snapshots only (`accounts_scanned`, `accounts_unscanned`, `counts`,
`launchpad_managed`, `existing`, `simulated`). It never reads a cloud account.

Snapshots live in `DiscoverySnapshot` (one per infrastructure and region set) and are served
until `DISCOVERY_CACHE_TTL_SECONDS` (default 300) passes. One run gets `DISCOVERY_TIMEOUT_SECONDS`
(default 8, under the gateway's 10-second upstream timeout; an overrun is a per-section `timeout`) and `DISCOVERY_MAX_ITEMS_PER_SECTION` (default 200).

## AWS

`api/cloud_providers/aws/discovery.py`. Per region, in parallel: EKS (`ListClusters`,
`DescribeCluster`, `ListNodegroups`, `DescribeNodegroup`, `ListFargateProfiles`), ECS
(`ListClusters`, `DescribeClusters` with tags and statistics), RDS and DocumentDB
(`DescribeDBInstances`, `DescribeDBClusters`), ElastiCache (`DescribeReplicationGroups`), ELBv2
(`DescribeLoadBalancers`, `DescribeTags`). Short client timeouts, two attempts, the scope's
deadline. `launchpad_managed` from the `launchpad:infra`, `launchpad:managed` or `ManagedBy`
tags. Costs are list-price estimates of the resource existing (EKS control plane, ALB hourly
charge, instance class tables), labelled with a `cost_note`.

Today's policy already grants `ecs:*`, `rds:*`, `elasticache:*` and `elasticloadbalancing:*`;
EKS reads are granted only to EKS infrastructures, and `eks:DescribeCluster` on clusters
Launchpad did not create is denied there, so until policy v15 the Kubernetes section is
`denied` (ECS infrastructures) or lists foreign clusters as `limited` (EKS infrastructures).

## Dashboard

- **Your cloud** page, `/dashboard/infrastructures/<id>/cloud`
  (`launchpad-frontend/app/dashboard/infrastructures/[id]/cloud/`): one tab per section with its
  count, a search box, a Managed-by filter (All, Launchpad, Existing), a region filter once more
  than one region is scanned, "Looked in" chips with *Add region*, a Refresh button that re-reads
  the account, and a table (name and id, status in the cloud's own words, details such as
  version, engine, class and node or task counts, region, created, list-price estimate with its
  note, console link). States: simulated notice on demo stacks, *No access to X* per section with
  the exact actions and the Refresh policy action for owners and admins, read failures with a
  retry, empty per section naming the regions looked in, not connected, provider without a port.
  *What Launchpad reads to build this page* lists `read_actions`.
- **Infrastructure page**: a *Your cloud* card with the counts from the cached inventory, hidden
  for providers without a port.
- **Overview**: a *Your cloud* panel with clusters, databases and load balancers across the
  organization's connected accounts ("You have 3 clusters and 2 databases across 2 accounts."),
  from cached snapshots only, with a link to read an account that has not been read yet.
- Components never name a provider: section labels, actions and console links come from the API;
  marks and copy nouns from `lib/providers/`. Capabilities carry `discovery: true` per provider
  with a port, which the Playwright spec (`e2e/tests/inventory.spec.ts`) iterates.

## Coming next

AWS policy v15 with the EKS read grants, the "Your cloud" page under each infrastructure and the
Overview summary card, the Playwright spec, and the GCP, Azure and BYO adapters.
