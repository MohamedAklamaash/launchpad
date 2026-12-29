/** Read-only inventory of what already exists in a connected account (docs/DISCOVERY.md). */

export type InventoryCategory =
  | 'networks'
  | 'compute'
  | 'kubernetes'
  | 'containers'
  | 'databases'
  | 'load_balancers'
  | 'storage'
  | 'registries'
  | 'dns'
  | 'cdn'
  | 'identity'
  | 'observability';
export const INVENTORY_CATEGORIES: InventoryCategory[] = [
  'networks',
  'compute',
  'kubernetes',
  'containers',
  'databases',
  'load_balancers',
  'storage',
  'registries',
  'dns',
  'cdn',
  'identity',
  'observability',
];

export type InventoryAccessStatus = 'ok' | 'denied' | 'error' | 'timeout' | 'unsupported';

/** Relationship keys a row may carry: ids of other rows. */
export type RelationKey = 'network' | 'subnet' | 'firewall' | 'parent';

/** One structured, display-only table inside a row (firewall rules, routes, listeners, ...). */
export type DetailRow = Record<string, string | number | boolean | null>;

export interface InventoryItem {
  id: string;
  kind: string;
  category: InventoryCategory;
  name: string;
  region: string | null;
  status: string | null;
  version: string | null;
  created_at: string | null;
  launchpad_managed: boolean;
  launchpad_infra_id: string | null;
  console_url: string | null;
  counts: Record<string, number>;
  attributes: Record<string, string>;
  est_monthly_usd: number | null;
  cost_note: string | null;
  access: 'full' | 'limited';
  tags: Record<string, string>;
  relations: Partial<Record<RelationKey, string[]>>;
  details: Record<string, DetailRow[]>;
  flags: string[];
  /** What the signed-in user's catalog offers on this row, each enabled or disabled with a reason. */
  available_actions?: ActionAvailability[];
}

export interface InventoryAccess {
  category: InventoryCategory;
  status: InventoryAccessStatus;
  region: string | null;
  actions: string[];
  message: string | null;
  /** The provider service inside the section this row is about, when a section has several. */
  service: string | null;
}

export interface InventorySection {
  category: InventoryCategory;
  label: string;
  count: number;
  truncated: boolean;
  access: InventoryAccess[];
  denied: boolean;
  unsupported: boolean;
  actions: string[];
  kinds: string[];
  flags: number;
}

export type FindingGroup = 'exposure' | 'cost' | 'hygiene' | 'version';
export type FindingSeverity = 'high' | 'medium' | 'low' | 'info';

export interface FindingsSummary {
  total: number;
  by_severity: Record<FindingSeverity, number>;
  by_group: Record<FindingGroup, number>;
  cost_leak_monthly_usd: number;
}

export interface Finding {
  id: string;
  flag: string;
  group: FindingGroup;
  severity: FindingSeverity;
  title: string;
  remedy: string;
  item_id: string;
  item_name: string;
  kind: string;
  category: InventoryCategory;
  region: string | null;
  launchpad_managed: boolean;
  launchpad_infra_id: string | null;
  console_url: string | null;
  est_monthly_usd: number | null;
  evidence: string | null;
}

export interface InventoryFiltersEcho {
  category: InventoryCategory | null;
  region: string | null;
  managed: boolean | null;
  q: string | null;
  kind: string | null;
  flag: string | null;
  related_to: string | null;
  sort: string | null;
}

export interface Inventory {
  infrastructure_id: string;
  provider: string;
  account_id: string;
  regions_scanned: string[];
  default_regions: string[];
  available_regions: string[];
  fetched_at: string;
  cached: boolean;
  ttl_seconds: number;
  simulated: boolean;
  partial: boolean;
  summary: Record<InventoryCategory, number>;
  findings_summary: FindingsSummary;
  sections: InventorySection[];
  read_actions: string[];
  denied_actions: string[];
  /** True for owners and admins of an infrastructure whose provider has actions. */
  can_act?: boolean;
  action_catalog?: ActionSpec[];
  filters: InventoryFiltersEcho;
  page: { number: number; size: number; total: number };
  items: InventoryItem[];
}

export interface InventoryFindings {
  infrastructure_id: string;
  provider: string;
  account_id: string;
  regions_scanned: string[];
  fetched_at: string;
  cached: boolean;
  simulated: boolean;
  partial: boolean;
  summary: FindingsSummary;
  groups: FindingGroup[];
  severities: FindingSeverity[];
  filters: { group: FindingGroup | null; severity: FindingSeverity | null; region: string | null; managed: boolean | null };
  page: { number: number; size: number; total: number };
  findings: Finding[];
}

export interface InventoryTopology {
  infrastructure_id: string;
  provider: string;
  fetched_at: string;
  cached: boolean;
  simulated: boolean;
  network: InventoryItem;
  subnets: { subnet: InventoryItem; items: InventoryItem[] }[];
  unplaced: InventoryItem[];
}

export interface InventoryQuery {
  refresh?: boolean;
  /** Serve the fresh snapshot or get nothing back; never reads the account. */
  cachedOnly?: boolean;
  regions?: string[];
  category?: InventoryCategory | null;
  region?: string | null;
  managed?: boolean | null;
  q?: string | null;
  kind?: string | null;
  flag?: string | null;
  relatedTo?: string | null;
  /** Column name, `-` prefix for descending. */
  sort?: string | null;
  page?: number;
  pageSize?: number;
}

export interface InventoryFindingsQuery {
  regions?: string[];
  group?: FindingGroup | null;
  severity?: FindingSeverity | null;
  region?: string | null;
  managed?: boolean | null;
  page?: number;
  pageSize?: number;
}

export interface InventorySummary {
  accounts_scanned: number;
  accounts_unscanned: string[];
  counts: Record<InventoryCategory, number>;
  launchpad_managed: number;
  existing: number;
  simulated: boolean;
  findings: { total: number; high: number; medium: number; cost_leak_monthly_usd: number };
}

/** Safe actions on discovered resources (docs/INVENTORY_ACTIONS.md): the catalog comes from the API, per provider. */
export interface ActionSpec {
  id: string;
  label: string;
  title: string;
  /** Plain words; `{name}` stands for the resource's name. */
  consequence: string;
  destructive: boolean;
  typed_confirmation: boolean;
  kinds: string[];
  needs: string[];
}

export interface ActionAvailability {
  id: string;
  enabled: boolean;
  reason: string | null;
}

export interface InventoryActionBody {
  action: string;
  kind: string;
  resource_id: string;
  region?: string | null;
  confirm_name?: string;
  tags?: Record<string, string>;
  remove_tags?: string[];
}

export interface InventoryActionResult {
  outcome: 'done' | 'already';
  message: string;
  name: string;
  status: string | null;
  action: string;
  resource_id: string;
  simulated: boolean;
}
