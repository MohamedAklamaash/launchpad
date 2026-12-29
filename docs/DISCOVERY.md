# Discovery: what already exists in a connected account

**Status:** port, model, API, snapshot cache, the AWS adapter (twelve sections, real reads and the demo
inventory), the Findings and Topology views and the dashboard page are on `main`. The AWS policy grants
discovery needs are v15 (EKS reads, #451) and v16 (Auto Scaling groups and CloudWatch alarms, #456); every
other read was already granted. GCP, Azure and BYO adapters read the core four sections; the other eight
are reported as `unsupported` for them. The AWS adapter has been proven read-only against a real account
(`scripts/verify-discovery-aws.py`); no Beta provider's discovery has run against a real account.

Launchpad deploys into a customer's own account. Discovery is the read-only half of being that
account's single pane: once an account is connected, and before anything is provisioned, the
dashboard lists what is already there, networks first, says which of it Launchpad manages, raises
the signals an SRE looks for (public exposure, cost leaks, hygiene, versions past standard support),
and links each row to the cloud console. Nothing is created, changed or read beyond list/describe/get
calls; no object, secret, kubeconfig or connection string is ever read.

## The port

`deployment-services/infrastructure-service/api/cloud_providers/discovery.py` holds the
contract; one `DiscoveryPort` per provider lives under `api/cloud_providers/<provider>/` and is
returned by the adapter's `discovery_port()` (`adapters/base.py`; `None` = not yet). The
registry's `discovery_providers()` lists the providers that have one.

```python
class DiscoveryPort:
    provider_id: str
    def section_labels(self) -> dict            # {category: provider wording}, e.g. "Networks (VPC)"
    def supported_categories(self) -> tuple     # the categories this port reads (default: the ones it labels)
    def required_actions(self) -> tuple          # every read action the port can issue
    def actions_for(self, category) -> tuple     # the subset one section needs (shown when denied)
    def discover(self, infra, credentials, scope) -> Inventory
    def demo_inventory(self, infra, scope) -> Inventory
```

- The **service** authenticates. It calls `adapter.discovery_credentials(infra)` (default: the
  same short-lived session `provisioning_credentials` uses) and passes the dict to `discover`.
  The port never stores, logs or returns it.
- The service narrows `scope.categories` to `supported_categories()` before calling the port and
  adds an `unsupported` section (data, not an error) for every other category, so a port written
  for the core four never sees a category it cannot read.
- `scope.regions` is the complete set of regions to scan: `adapter.discovery_regions(infra)`
  (the infrastructure's own region) plus the ones the user picked. Never a provider's whole
  region list. Region-less services (buckets, zones, CDN, IAM) are read once under region `global`.
  `scope.remaining_seconds()` is the time budget and `scope.max_items_per_section` the row cap.
- Demo deployments and `is_mock` infrastructures call `demo_inventory`: deterministic rows
  derived from hashes of the full infrastructure id (never a UUID prefix), with
  `Inventory.simulated = True`. The dashboard labels them as simulated.

## The model

| Type | Fields |
|---|---|
| `DiscoveryScope` | `regions`, `categories` (default all twelve), `timeout_seconds`, `max_items_per_section` |
| `InventoryItem` | `id` (provider-native), `kind`, `category`, `name`, `region` (or `global`), `status`, `version`, `created_at`, `launchpad_managed`, `launchpad_infra_id`, `console_url`, `counts` (ints), `attributes` (strings), `est_monthly_usd`, `cost_note`, `access` (`full`/`limited`), `tags` (the resource's own, cleaned by `clean_tags`), `relations` (`network`, `subnet`, `firewall`, `parent`: ids of other rows), `details` (structured display-only tables: `inbound`, `outbound`, `routes`, `entries`, `listeners`, `target_groups`, `node_groups`, `instances`, `volumes`, `origins`), `flags` (SRE signals from `FLAGS`) |
| `SectionAccess` | `category`, `status` (`ok`, `denied`, `error`, `timeout`, `unsupported`), `region`, `service` (the provider service inside the section, when it has several), `actions`, `message` |
| `Section` | `category`, `label`, `items`, `access`, `truncated`; `.denied`, `.unsupported` |
| `Inventory` | `provider`, `account_id`, `regions_scanned`, `sections` (one per category), `fetched_at`, `simulated`, `partial` |
| `Finding` (`findings.py`) | `id`, `flag`, `group` (`exposure`, `cost`, `hygiene`, `version`), `severity` (`high`, `medium`, `low`, `info`), `title`, `remedy`, `evidence`, the row's id/name/kind/category/region/managed/console, `est_monthly_usd` (cost findings only) |

Categories, in order: `networks`, `compute`, `kubernetes`, `containers`, `databases`,
`load_balancers`, `storage`, `registries`, `dns`, `cdn`, `identity`, `observability`
(`CORE_CATEGORIES` are the middle four every port had first). Each maps to one dashboard tab; a
provider puts its own services behind them.

`kind` is spelled like the teardown catalog's resource kinds (`ec2:vpc`, `ec2:subnet`,
`ec2:security-group`, `ec2:natgateway`, `eks:cluster`, `rds:db`, `s3:bucket`, `ecr:repository`,
`route53:hostedzone`, `cloudfront:distribution`, `logs:log-group`), so labels and per-day prices
(`aws/teardown/resources.json`, `usd_per_day`) are shared with it: a NAT gateway, an address, a volume,
a load balancer cost the same on both pages. Instance and database classes use small per-class tables
in the adapter. Discovery does not reuse the teardown `Resource` type itself.

`launchpad_managed` comes from the provider's tag or label contract (`shared/tag_contract.py`), with
the infrastructure id in `launchpad_infra_id` when the tag carries one.

### Flags and findings

A port only decides *that* a row has a signal (`InventoryItem.flags`); `findings.py` owns wording,
severity, group and cost attribution, so every provider's rows produce the same Findings tab.

| Group | Flags |
|---|---|
| exposure | `open_to_world` (high: an inbound rule from `0.0.0.0/0` or `::/0` on anything but tcp 80/443), `public_database`, `public_bucket` (high), `public_instance` (low), `open_web`, `internet_facing`, `public_subnet` (info) |
| cost | `idle_nat` (medium: no workload row sits in its network; a heuristic, the finding says so), `no_healthy_targets` (medium), `unattached_ip`, `unattached_volume`, `stopped_with_volumes` (low); each carries the row's own list-price estimate |
| hygiene | `unencrypted`, `no_backups` (medium), `no_flow_logs`, `no_retention`, `untagged` (low), `no_versioning`, `single_az` (info) |
| version | `eol_version` (medium: past the provider's standard support), `eol_soon` (low: within 90 days). Dates are the adapter's small tables (`EKS_STANDARD_SUPPORT_END`, `RDS_STANDARD_SUPPORT_END`), approximate and dated in the source |

## Rules

- **Read-only.** Only the actions in `required_actions()`, all list/describe/get. They are
  granted through the provider's versioned `policy.json` (AWS: `aws/iam_policy/policy.json`;
  others: `<provider>/policy.json`), so the Refresh policy flow delivers them and the
  dashboard can show exactly which actions Launchpad uses.
- **No secrets.** No credential, kubeconfig, connection string, secret value, environment
  variable or object is read or returned. `InventoryItem` refuses attribute and detail keys that look
  like one; `clean_tags` drops secret-looking tag keys instead of failing.
- **No access is data.** A refused read becomes a `SectionAccess(status="denied", service=...,
  actions=...)` on that section, in that region, for that service; the other services and sections
  still fill (EC2 ok, Auto Scaling denied is one Compute section with two access rows). A listed
  resource whose describe call was refused is kept with `access="limited"`.
- **Bounded.** Per-region, per-service parallelism is the port's, but it stops at the scope's
  deadline and row cap, with short client timeouts and bounded retries, and never waits on a slow
  region past the request budget. A region that times out gets `SectionAccess(status="timeout")`.
- **Generic everywhere else.** Service, API, cache and UI read the inventory only; no
  `if provider == ...` outside `api/cloud_providers/` (`test_cloud_provider_ports.py`).

## API

`GET /api/infrastructures/<id>/inventory/` (gateway; service route `infrastructure-inventory`),
for every organization role (`Capability.VIEW`), tenant-isolated like every other infrastructure
route (a foreign id is a 404).

| Query | Meaning |
|---|---|
| `cached=1` | Serve the fresh snapshot or answer 204 (no body); never reads the account. The infrastructure card uses it. |
| `refresh=1` | Read the account again instead of serving the snapshot. Own per-user budget (`RATE_BUDGET_DISCOVERY_REFRESH_*`); a 429 carries `code: refresh_too_soon` and `Retry-After`. |
| `regions=a,b` | Extra regions from the provider's catalog, added to the infrastructure's own; at most `DISCOVERY_MAX_REGIONS` in total. Each region set has its own snapshot. |
| `category`, `region`, `managed=true|false`, `q`, `kind`, `flag`, `related_to` | Filters over the cached rows. `q` searches name, id, kind, status, attributes, tags and relation ids. `related_to=<row id>` keeps the rows that point at it (a network, a subnet) plus the row itself. |
| `sort` | `name`, `status`, `kind`, `region`, `created_at`, `est_monthly_usd`, `flags`; `-` prefix for descending. |
| `page`, `page_size` (max 200) | Pagination over the filtered rows. The cloud is never read per page. |
| `view=findings` | The Findings tab: every flag on every row as a `Finding`, most severe (then most expensive) first; filters `group`, `severity`, `region`, `managed`; `summary` with counts per severity and group and `cost_leak_monthly_usd`. |
| `view=topology&network=<id>` | One network with `subnets` (each with the rows placed in it by their `subnet` relation) and `unplaced` network-wide rows. 404 for an unknown id. |
| `export=csv|json` | Every filtered row, no pagination, as an attachment (`Content-Disposition`); the CSV flattens attributes, counts, tags and relations into `attr:`, `count:`, `tag:` columns. |

Response: `provider`, `account_id`, `regions_scanned`, `default_regions`, `available_regions`,
`fetched_at`, `cached`, `ttl_seconds`, `simulated`, `partial`, `summary` (count per category),
`findings_summary`, `sections` (label, count, `access` rows, `denied`, `unsupported`, the `actions`
that section needs, the `kinds` it holds, its `flags` count), `read_actions`, `denied_actions`,
`filters`, `page`, `items`.

Errors: 409 `infrastructure_not_connected`, 409 `discovery_unavailable`, 502 `discovery_failed`
(nothing is cached), 400 for a bad filter, flag, view, export format or region.

`GET /api/infrastructures/inventory-summary/` returns counts across the caller's organization
from cached snapshots only (`accounts_scanned`, `accounts_unscanned`, `counts`, `launchpad_managed`,
`existing`, `simulated`, `findings` totals). It never reads a cloud account.

Snapshots live in `DiscoverySnapshot` (one per infrastructure and region set) and are served
until `DISCOVERY_CACHE_TTL_SECONDS` (default 300) passes. One run gets `DISCOVERY_TIMEOUT_SECONDS`
(default 8, under the gateway's 10-second upstream timeout; an overrun is a per-section `timeout`) and
`DISCOVERY_MAX_ITEMS_PER_SECTION` (default 200). Older snapshots without the new fields still load
(every new field defaults).

## AWS

`api/cloud_providers/aws/discovery.py`; one reader per (section, AWS service), regional ones per
region in parallel, global ones once, one boto3 session per region:

| Section | Reads | Rows and signals |
|---|---|---|
| Networks (`ec2`) | DescribeVpcs, Subnets, RouteTables, InternetGateways, NatGateways, VpcEndpoints, VpcPeeringConnections, TransitGatewayAttachments, SecurityGroups, NetworkAcls, FlowLogs, Addresses (in parallel) | VPC (CIDR, default, tenancy, flow logs; `no_flow_logs`), subnet (CIDR, AZ, free IPs, public/private by its route table or the main one routing `0.0.0.0/0` to an `igw-`; `public_subnet`), route table (routes), IGW, NAT (`idle_nat` when no workload row sits in its network), endpoint (interface endpoints priced per AZ), peering, TGW attachment, security group (rule summary in `details.inbound/outbound`; `open_to_world`/`open_web`), NACL (entries), elastic IP (`unattached_ip`) |
| Compute (`ec2`, `autoscaling`) | DescribeInstances; DescribeAutoScalingGroups | instance (state, type, AZ, internal/public IP, platform, instance profile, SGs, subnet, volumes; `stopped_with_volumes`, `public_instance`; on-demand price while running), ASG (min/max/desired, instances, launch template) |
| Kubernetes (`eks`) | ListClusters, DescribeCluster, ListNodegroups, DescribeNodegroup, ListFargateProfiles | cluster (version, endpoint access, control plane logs, node groups in `details`; `eol_version`/`eol_soon`, `internet_facing` for a public endpoint open to `0.0.0.0/0`) |
| Containers (`ecs`) | ListClusters, DescribeClusters (tags, statistics) | cluster (services, running and pending tasks, capacity providers) |
| Databases (`rds`, `elasticache`) | DescribeDBInstances, DescribeDBClusters; DescribeReplicationGroups | instance/cluster (engine, class, Multi-AZ, encryption, public accessibility, backup retention, storage; `public_database`, `unencrypted`, `no_backups`, `single_az`, EOL hints), cache (nodes, encryption at rest and in transit) |
| Load balancers (`elasticloadbalancing`) | DescribeLoadBalancers, Tags, Listeners, TargetGroups, TargetHealth (per balancer, capped) | balancer (type, scheme, zones, subnets, SGs, listeners and target groups with healthy counts in `details`; `internet_facing`, `no_healthy_targets`) |
| Storage (`s3`, `ec2`) | ListAllMyBuckets, GetBucketLocation, GetBucketPublicAccessBlock, GetBucketPolicyStatus, GetBucketVersioning, GetEncryptionConfiguration, GetBucketTagging (per bucket, in parallel, capped); DescribeVolumes, DescribeSnapshots (self) | bucket metadata only (`public_bucket` when the block is incomplete or the policy is public, `unencrypted`, `no_versioning`), volume (size, type, attachment; `unattached_volume`, `unencrypted`), one snapshot summary row per region |
| Registries (`ecr`) | DescribeRepositories, ListImages, ListTagsForResource | repository (image count, tag mutability, scan on push, encryption) |
| DNS (`route53`, global) | ListHostedZones | zone (public/private, record count) |
| CDN (`cloudfront`, global) | ListDistributions | distribution (aliases, origins, status, price class) |
| Identity (`iam`, global) | GetAccountSummary, GetRole, ListAttachedRolePolicies, ListRolePolicies | the account's counts (roles, users, groups, policies, root MFA) and `LaunchpadDeploymentRole` (last used, policies, trust); a missing role is not an error |
| Observability (`cloudwatch`, `logs`) | DescribeAlarms; DescribeLogGroups | alarm (state, metric, threshold), log group (stored bytes, retention; `no_retention`) |

Every action above is covered by the base policy's existing grants (`ec2:*`, `ecs:*`, `rds:*`,
`elasticache:*`, `elasticloadbalancing:*`, `s3:*`, `ecr:*`, `logs:*`, `iam:*`, the route53 and
cloudfront reads) plus v15 (EKS) and v16 (`autoscaling:DescribeAutoScalingGroups`,
`cloudwatch:DescribeAlarms`); `test_every_discovery_read_is_granted_by_the_base_policy` keeps it so.
Until a customer re-runs Refresh policy, a section whose service lacks its grant is `denied` with
exactly the missing actions, and every other section fills.

### Proving it against a real account

`scripts/verify-discovery-aws.py` runs the adapter with a local AWS CLI profile and diffs ids and
counts per category against raw `aws ec2 describe-*` (and the other services') output, printing
PASS/FAIL per check, plus the public-subnet and open-security-group classifications against the raw
route tables and rules, the no-secret rule and the snapshot round trip. Only describe/list/get calls
are made, by the adapter and by the script.

```bash
AWS_PROFILE=<profile> python scripts/verify-discovery-aws.py --regions us-east-2,us-east-1 --expect-denied us-east-1
```

A region an SCP denies must come back as `denied` sections, never a crash: `--expect-denied`
checks exactly that. The run proves the adapter pulls everything the CLI sees as the profile's
principal; whether `LaunchpadDeploymentPolicy` grants it is the policy test above.

## Dashboard

- **Your cloud** page, `/dashboard/infrastructures/<id>/cloud`
  (`launchpad-frontend/app/dashboard/infrastructures/[id]/cloud/`): one tab per section with its count
  (unsupported sections greyed with a dash), then **Findings** (count and worst-severity dot) and
  **Topology**. Inventory view: search (name, id, tag, CIDR), Managed-by, resource kind and signal
  filters, region chips (click to filter when more than one, *Add region* to scan another), a sortable
  table (name, status, details, signals, region, created, list-price estimate, console link) whose rows
  open the **drawer**: status, every attribute and count, cost per month and day with its note, signals
  with severity, related rows (click one to filter the table to what is in it), detail tables (rules,
  routes, listeners, target groups, node groups), tags, console link, *View topology* for a network and
  *Remove with the infrastructure* for a Launchpad-managed row (opens the teardown dialog through
  `?action=delete-everything`). **Export** downloads the filtered rows as CSV or JSON.
  Findings view: four stat tiles, type and severity filters, a table with severity, the finding and its
  evidence, what to do, the cost, and the one-click way out (console for an existing resource, teardown
  for a managed one). Topology view: a network picker, subnets as columns (public ones marked) with the
  rows placed in them, network-wide rows underneath; everything clickable into the drawer.
  States: simulated notice on demo stacks, *No access to X* per section with the exact actions and the
  Refresh policy action for owners and admins, *X are not listed for <provider> yet* for unsupported
  sections, read failures with a retry, empty per section naming the regions looked in, not connected,
  provider without a port, phone layout at 375 px. `?view=`, `?category=`, `?flag=` deep-link into a view.
- **Infrastructure page**: a *Your cloud* card with the counts and findings from the cached inventory.
- **Overview**: a *Your cloud* panel with networks, clusters, databases and findings across the
  organization's connected accounts, from cached snapshots only.
- **Command palette**: *Your cloud: <name>* and *Findings: <name>* per connected infrastructure.
- Components never name a provider: section labels, actions, kinds and console links come from the API;
  marks and copy nouns from `lib/providers/`. Capabilities carry `discovery: true` per provider
  with a port, which the Playwright spec (`e2e/tests/inventory.spec.ts`) iterates; the roles and names
  it relies on are in `e2e/SELECTORS.md`.

## Changing what you find

A small set of safe actions (start/stop/reboot, tags, deleting unattached leftovers) on the rows listed here:
[INVENTORY_ACTIONS.md](INVENTORY_ACTIONS.md).

## Not yet

- An "all enabled regions" scan: a run is synchronous inside the request budget, so it stays at
  `DISCOVERY_MAX_REGIONS` user-picked regions; scanning every enabled region needs a background read
  with a `scanning` snapshot state the page polls.
- GCP, Azure and BYO networks, compute, storage and the rest: their ports read the core four and report
  the other sections as `unsupported`.
- Idle detection from metrics (NAT bytes, LB request counts): today's idle signals are structural.
