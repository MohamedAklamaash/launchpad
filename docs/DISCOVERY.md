# Discovery: what already exists in a connected account

**Status:** port and model on `main`; the API, the AWS adapter, the policy grants and the
dashboard page land in the following PRs (lp-disc-core). GCP, Azure and BYO adapters: lp-disc-providers.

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

## Coming next

`GET /api/infrastructures/<id>/inventory/` (viewer and up in the organization; tenant-isolated;
cached per infrastructure and region set with a TTL; `?refresh=1` re-reads the account under its
own rate budget; filters and pagination over the cached rows; `?regions=` adds regions from the
provider's catalog), a summary for the Overview page, the "Your cloud" page under each
infrastructure, and the AWS adapter.
