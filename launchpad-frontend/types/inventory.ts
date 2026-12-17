/** Read-only inventory of what already exists in a connected account (docs/DISCOVERY.md). */

export type InventoryCategory = 'kubernetes' | 'containers' | 'databases' | 'load_balancers';
export const INVENTORY_CATEGORIES: InventoryCategory[] = ['kubernetes', 'containers', 'databases', 'load_balancers'];

export type InventoryAccessStatus = 'ok' | 'denied' | 'error' | 'timeout' | 'unsupported';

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
}

export interface InventoryAccess {
  category: InventoryCategory;
  status: InventoryAccessStatus;
  region: string | null;
  actions: string[];
  message: string | null;
}

export interface InventorySection {
  category: InventoryCategory;
  label: string;
  count: number;
  truncated: boolean;
  access: InventoryAccess[];
  denied: boolean;
  actions: string[];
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
  sections: InventorySection[];
  read_actions: string[];
  denied_actions: string[];
  filters: { category: InventoryCategory | null; region: string | null; managed: boolean | null; q: string | null };
  page: { number: number; size: number; total: number };
  items: InventoryItem[];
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
}
