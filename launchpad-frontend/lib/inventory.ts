import type { Tone } from '@/components/ui/status-badge';
import type { FindingGroup, FindingSeverity, InventoryCategory, InventoryItem, InventorySummary } from '@/types/inventory';

/** A cloud's own lifecycle words (ACTIVE, available, creating, ...) folded onto the dashboard's tones. */
export function inventoryStatusTone(status?: string | null): { tone: Tone; pulse: boolean; label: string } {
  const s = (status ?? '').toLowerCase().replace(/_/g, ' ');
  if (!s) return { tone: 'muted', pulse: false, label: 'Unknown' };
  const label = s.charAt(0).toUpperCase() + s.slice(1);
  if (/^(active|available|running|ready|succeeded|provisioned|inservice|in service|ok|attached|deployed|healthy|completed|used|restricted|private|main|associated|enabled|scan on push|mfa on root|public and private)$/.test(s)) {
    return { tone: 'success', pulse: false, label };
  }
  if (/creating|provisioning|updating|modifying|pending|starting|backing|upgrading|rebooting|configuring|snapshotting|in-progress|inprogress/.test(s)) {
    return { tone: 'brand', pulse: true, label };
  }
  if (/deleting|failed|degraded|stopped|error|inaccessible|incompatible|unhealthy|^alarm$|open to the world|^public$|no mfa|detached|unattached|never expires/.test(s)) {
    return { tone: 'destructive', pulse: false, label };
  }
  if (/insufficient|web only|limited|unassociated|disabled|never used|no scan|custom|mixed|day retention/.test(s)) return { tone: 'warning', pulse: false, label };
  return { tone: 'muted', pulse: false, label };
}

export const COUNT_LABELS: Record<string, [string, string]> = {
  nodes: ['node', 'nodes'],
  node_groups: ['node group', 'node groups'],
  node_pools: ['node pool', 'node pools'],
  fargate_profiles: ['Fargate profile', 'Fargate profiles'],
  services: ['service', 'services'],
  tasks: ['task', 'tasks'],
  pending_tasks: ['pending task', 'pending tasks'],
  pods: ['pod', 'pods'],
  container_instances: ['instance', 'instances'],
  members: ['member', 'members'],
  namespaces: ['namespace', 'namespaces'],
  revisions: ['revision', 'revisions'],
  replicas: ['replica', 'replicas'],
  subnets: ['subnet', 'subnets'],
  public_subnets: ['public subnet', 'public subnets'],
  flow_logs: ['flow log', 'flow logs'],
  free_ips: ['free IP', 'free IPs'],
  routes: ['route', 'routes'],
  inbound_rules: ['inbound rule', 'inbound rules'],
  outbound_rules: ['outbound rule', 'outbound rules'],
  entries: ['entry', 'entries'],
  volumes: ['volume', 'volumes'],
  volume_gib: ['GiB of volumes', 'GiB of volumes'],
  gib: ['GiB', 'GiB'],
  iops: ['IOPS', 'IOPS'],
  snapshots: ['snapshot', 'snapshots'],
  unencrypted: ['unencrypted', 'unencrypted'],
  instances: ['instance', 'instances'],
  healthy: ['healthy', 'healthy'],
  min: ['min', 'min'],
  max: ['max', 'max'],
  desired: ['desired', 'desired'],
  listeners: ['listener', 'listeners'],
  target_groups: ['target group', 'target groups'],
  targets: ['target', 'targets'],
  healthy_targets: ['healthy target', 'healthy targets'],
  backup_days: ['day of backups', 'days of backups'],
  storage_gib: ['GiB of storage', 'GiB of storage'],
  images: ['image', 'images'],
  records: ['record', 'records'],
  origins: ['origin', 'origins'],
  aliases: ['alias', 'aliases'],
  roles: ['role', 'roles'],
  users: ['user', 'users'],
  groups: ['group', 'groups'],
  policies: ['policy', 'policies'],
  attached_policies: ['attached policy', 'attached policies'],
  inline_policies: ['inline policy', 'inline policies'],
  actions: ['action', 'actions'],
  stored_mib: ['MiB stored', 'MiB stored'],
  retention_days: ['day retention', 'day retention'],
};

export function countLabel(key: string, value: number): string {
  const [one, many] = COUNT_LABELS[key] ?? [key.replace(/_/g, ' '), key.replace(/_/g, ' ')];
  return `${value} ${value === 1 ? one : many}`;
}

/** Counts worth a glance in a table cell, in a stable order. */
const CELL_COUNTS = ['nodes', 'node_groups', 'services', 'tasks', 'pods', 'members', 'subnets', 'free_ips', 'routes', 'inbound_rules',
  'instances', 'desired', 'listeners', 'healthy_targets', 'targets', 'gib', 'snapshots', 'images', 'records', 'origins', 'roles', 'users',
  'stored_mib', 'backup_days'];

export function itemCounts(item: InventoryItem): string[] {
  return CELL_COUNTS.filter((k) => k in item.counts).slice(0, 3).map((k) => countLabel(k, item.counts[k] ?? 0));
}

const ATTRIBUTE_ORDER = ['engine', 'instance_class', 'instance_type', 'cidr', 'zone', 'exposure', 'mode', 'lb_type', 'scheme', 'tier',
  'location', 'cluster', 'endpoint_type', 'volume_type', 'public_ip', 'internal_ip', 'metric'];

export function itemAttributes(item: InventoryItem): string[] {
  return ATTRIBUTE_ORDER.filter((k) => item.attributes[k]).slice(0, 4).map((k) => item.attributes[k] as string);
}

export const ATTRIBUTE_LABELS: Record<string, string> = {
  cidr: 'CIDR', ipv6: 'IPv6', zone: 'Availability zone', zones: 'Availability zones', exposure: 'Exposure', default: 'Default network',
  tenancy: 'Tenancy', flow_logs: 'Flow logs', auto_public_ip: 'Public IP on launch', route_table: 'Route table',
  connectivity: 'Connectivity', public_ip: 'Public IP', internal_ip: 'Internal IP', allocation: 'Allocation', attached_to: 'Attached to',
  endpoint_type: 'Endpoint type', service: 'Service', requester: 'Requester network', accepter: 'Accepter network',
  accepter_account: 'Accepter account', accepter_region: 'Accepter region', transit_gateway: 'Transit gateway', resource_type: 'Resource type',
  resource: 'Resource', description: 'Description', instance_type: 'Instance type', instance_class: 'Instance class', platform: 'Platform',
  architecture: 'Architecture', instance_profile: 'Instance profile', image: 'Image', key_pair: 'Key pair', lifecycle: 'Lifecycle',
  launch_template: 'Launch template', launch_configuration: 'Launch configuration', health_check: 'Health check', mode: 'Mode',
  endpoint_access: 'Endpoint access', platform_version: 'Platform version', control_plane_logs: 'Control plane logs',
  support_ends: 'Standard support ends', capacity_providers: 'Capacity providers', engine: 'Engine', cluster: 'Cluster',
  multi_az: 'Multi-AZ', encrypted: 'Encrypted', publicly_accessible: 'Publicly accessible', storage_type: 'Storage type',
  auto_minor_upgrade: 'Auto minor upgrade', deletion_protection: 'Deletion protection', cluster_mode: 'Cluster mode', lb_type: 'Type',
  scheme: 'Scheme', dns_name: 'DNS name', ip_address_type: 'IP address type', public_access_block: 'Public access block',
  bucket_policy: 'Bucket policy', versioning: 'Versioning', encryption: 'Encryption', volume_type: 'Volume type', device: 'Device',
  summary: 'Note', uri: 'URI', tag_mutability: 'Tag mutability', image_count: 'Image count', comment: 'Comment', domain: 'Domain',
  aliases: 'Aliases', origins: 'Origins', price_class: 'Price class', http_version: 'HTTP version', last_used: 'Last used',
  last_used_region: 'Last used in', max_session: 'Max session', policies: 'Policies', trust: 'Trust', metric: 'Metric',
  threshold: 'Threshold', actions_enabled: 'Actions enabled', state_reason: 'State reason', log_class: 'Log class', tier: 'Tier',
  location: 'Location',
};

export function attributeLabel(key: string): string {
  return ATTRIBUTE_LABELS[key] ?? key.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

export const RELATION_LABELS: Record<string, string> = {
  network: 'Network', subnet: 'Subnets', firewall: 'Security groups', parent: 'Attached to',
};

export const DETAIL_LABELS: Record<string, string> = {
  inbound: 'Inbound rules', outbound: 'Outbound rules', routes: 'Routes', entries: 'ACL entries', listeners: 'Listeners',
  target_groups: 'Target groups', node_groups: 'Node groups', instances: 'Instances', volumes: 'Volumes', origins: 'Origins',
};

export function detailLabel(key: string): string {
  return DETAIL_LABELS[key] ?? key.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

export function formatMonthly(usd: number | null | undefined): string | null {
  if (usd === null || usd === undefined) return null;
  if (usd === 0) return '$0';
  const rounded = usd >= 100 ? Math.round(usd) : Math.round(usd * 10) / 10;
  return `about $${rounded.toLocaleString('en-US')} a month`;
}

export function formatMonthlyShort(usd: number | null | undefined): string | null {
  if (usd === null || usd === undefined) return null;
  if (usd === 0) return '$0';
  return `~$${usd >= 100 ? Math.round(usd).toLocaleString('en-US') : (Math.round(usd * 10) / 10).toLocaleString('en-US')}/mo`;
}

export function formatDailyShort(usdMonthly: number | null | undefined): string | null {
  if (usdMonthly === null || usdMonthly === undefined) return null;
  if (usdMonthly === 0) return '$0/day';
  const daily = usdMonthly / 30;
  return `~$${daily >= 10 ? Math.round(daily).toLocaleString('en-US') : (Math.round(daily * 100) / 100).toLocaleString('en-US')}/day`;
}

const CATEGORY_NOUNS: Record<InventoryCategory, [string, string]> = {
  networks: ['network', 'networks'],
  compute: ['instance', 'instances'],
  kubernetes: ['cluster', 'clusters'],
  containers: ['container service', 'container services'],
  databases: ['database', 'databases'],
  load_balancers: ['load balancer', 'load balancers'],
  storage: ['storage resource', 'storage resources'],
  registries: ['registry', 'registries'],
  dns: ['DNS zone', 'DNS zones'],
  cdn: ['CDN distribution', 'CDN distributions'],
  identity: ['identity resource', 'identity resources'],
  observability: ['alarm or log group', 'alarms and log groups'],
};

export function categoryNoun(category: InventoryCategory, count: number): string {
  const [one, many] = CATEGORY_NOUNS[category] ?? [category, category];
  return `${count} ${count === 1 ? one : many}`;
}

/** "3 networks, 4 clusters and 2 databases in us-east-2": the categories with rows, biggest first, at most four. */
export function inventorySentence(counts: Partial<Record<InventoryCategory, number>>, regions: string[] = []): string {
  const clusters = (counts.kubernetes ?? 0) + (counts.containers ?? 0);
  const parts: [number, string][] = [];
  for (const [category, count] of Object.entries(counts) as [InventoryCategory, number][]) {
    if (!count || category === 'kubernetes' || category === 'containers') continue;
    parts.push([count, categoryNoun(category, count)]);
  }
  if (clusters > 0) parts.push([clusters, `${clusters} ${clusters === 1 ? 'cluster' : 'clusters'}`]);
  parts.sort((a, b) => b[0] - a[0]);
  const names = parts.slice(0, 4).map((p) => p[1]);
  const where = regions.length ? ` in ${regions.join(', ')}` : '';
  if (names.length === 0) return `Nothing found${where}.`;
  const list = names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return `${list}${where}.`;
}

/** "You have 3 clusters and 2 databases across 2 accounts." Clusters fold Kubernetes and container services together. */
export function summarySentence(summary: InventorySummary): string {
  const accounts = `${summary.accounts_scanned} ${summary.accounts_scanned === 1 ? 'account' : 'accounts'}`;
  const sentence = inventorySentence(summary.counts);
  if (sentence.startsWith('Nothing found')) return `Nothing found yet across ${accounts}.`;
  return `You have ${sentence.slice(0, -1)} across ${accounts}.`;
}

export const SEVERITY_TONE: Record<FindingSeverity, Tone> = { high: 'destructive', medium: 'warning', low: 'brand', info: 'muted' };
export const SEVERITY_LABEL: Record<FindingSeverity, string> = { high: 'High', medium: 'Medium', low: 'Low', info: 'Info' };
export const GROUP_LABEL: Record<FindingGroup, string> = {
  exposure: 'Public exposure', cost: 'Cost leak', hygiene: 'Hygiene', version: 'Versions',
};

/** Short wording for a flag chip on a row; the Findings tab carries the full sentence from the API. */
export const FLAG_LABELS: Record<string, { label: string; severity: FindingSeverity }> = {
  open_to_world: { label: 'Open to 0.0.0.0/0', severity: 'high' },
  public_database: { label: 'Public database', severity: 'high' },
  public_bucket: { label: 'Public bucket', severity: 'high' },
  public_instance: { label: 'Public IP', severity: 'low' },
  open_web: { label: 'Web ports open', severity: 'info' },
  internet_facing: { label: 'Internet-facing', severity: 'info' },
  public_subnet: { label: 'Public subnet', severity: 'info' },
  idle_nat: { label: 'Idle NAT', severity: 'medium' },
  no_healthy_targets: { label: 'No healthy targets', severity: 'medium' },
  unattached_ip: { label: 'Unattached IP', severity: 'low' },
  unattached_volume: { label: 'Unattached volume', severity: 'low' },
  stopped_with_volumes: { label: 'Stopped, volumes bill', severity: 'low' },
  unencrypted: { label: 'Unencrypted', severity: 'medium' },
  no_backups: { label: 'No backups', severity: 'medium' },
  no_flow_logs: { label: 'No flow logs', severity: 'low' },
  no_retention: { label: 'No retention', severity: 'low' },
  untagged: { label: 'Untagged', severity: 'low' },
  no_versioning: { label: 'Versioning off', severity: 'info' },
  single_az: { label: 'Single AZ', severity: 'info' },
  eol_version: { label: 'Past standard support', severity: 'medium' },
  eol_soon: { label: 'Support ends soon', severity: 'low' },
};

export function flagLabel(flag: string): { label: string; severity: FindingSeverity } {
  return FLAG_LABELS[flag] ?? { label: flag.replace(/_/g, ' '), severity: 'info' };
}

/** The worst severity among a row's flags, for the row chip. */
export function worstSeverity(flags: string[]): FindingSeverity | null {
  const rank: FindingSeverity[] = ['high', 'medium', 'low', 'info'];
  let worst: FindingSeverity | null = null;
  for (const f of flags) {
    const s = flagLabel(f).severity;
    if (worst === null || rank.indexOf(s) < rank.indexOf(worst)) worst = s;
  }
  return worst;
}

/** A network row is one that other rows point at through their `network` relation. */
export function isNetworkKind(kind: string): boolean {
  return /(^|:)(vpc|network|virtualnetwork|vnet)s?$/i.test(kind);
}

/** Plain-language kind: "ec2:security-group" -> "Security group". */
export function kindLabel(kind: string): string {
  const tail = kind.split(/[:/.]/).pop() ?? kind;
  const words = tail.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[-_]/g, ' ').toLowerCase();
  const special: Record<string, string> = {
    natgateway: 'NAT gateway', 'vpc endpoint': 'VPC endpoint', vpc: 'VPC', 'elastic ip': 'Elastic IP', 'network acl': 'Network ACL',
    'vpc peering connection': 'VPC peering', 'transit gateway attachment': 'Transit gateway attachment', db: 'Database instance',
    loadbalancer: 'Load balancer', replicationgroup: 'Cache cluster', hostedzone: 'Hosted zone', 'log group': 'Log group',
    group: 'Auto Scaling group', account: 'Account summary', snapshot: 'Snapshots', distribution: 'Distribution',
  };
  return special[words] ?? words.replace(/^\w/, (c) => c.toUpperCase());
}
