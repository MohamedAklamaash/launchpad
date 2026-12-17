import type { Tone } from '@/components/ui/status-badge';
import type { InventoryCategory, InventoryItem, InventorySummary } from '@/types/inventory';

/** A cloud's own lifecycle words (ACTIVE, available, creating, ...) folded onto the dashboard's tones. */
export function inventoryStatusTone(status?: string | null): { tone: Tone; pulse: boolean; label: string } {
  const s = (status ?? '').toLowerCase().replace(/_/g, ' ');
  if (!s) return { tone: 'muted', pulse: false, label: 'Unknown' };
  const label = s.charAt(0).toUpperCase() + s.slice(1);
  if (/^(active|available|running|ready|succeeded|provisioned|inservice|in service)$/.test(s)) return { tone: 'success', pulse: false, label };
  if (/creating|provisioning|updating|modifying|pending|starting|backing|upgrading|rebooting|configuring|snapshotting/.test(s)) {
    return { tone: 'brand', pulse: true, label };
  }
  if (/deleting|failed|degraded|stopped|error|inaccessible|incompatible|unhealthy/.test(s)) return { tone: 'destructive', pulse: false, label };
  return { tone: 'muted', pulse: false, label };
}

export const COUNT_LABELS: Record<string, [string, string]> = {
  nodes: ['node', 'nodes'],
  node_groups: ['node group', 'node groups'],
  fargate_profiles: ['Fargate profile', 'Fargate profiles'],
  services: ['service', 'services'],
  tasks: ['task', 'tasks'],
  pods: ['pod', 'pods'],
  container_instances: ['instance', 'instances'],
  members: ['member', 'members'],
  namespaces: ['namespace', 'namespaces'],
  revisions: ['revision', 'revisions'],
  replicas: ['replica', 'replicas'],
};

export function countLabel(key: string, value: number): string {
  const [one, many] = COUNT_LABELS[key] ?? [key.replace(/_/g, ' '), key.replace(/_/g, ' ')];
  return `${value} ${value === 1 ? one : many}`;
}

/** Counts worth a glance in a table cell, in a stable order. */
export function itemCounts(item: InventoryItem): string[] {
  return Object.keys(COUNT_LABELS)
    .filter((k) => k in item.counts && k !== 'container_instances')
    .map((k) => countLabel(k, item.counts[k] ?? 0));
}

const ATTRIBUTE_ORDER = ['engine', 'instance_class', 'mode', 'lb_type', 'scheme', 'tier', 'location', 'cluster'];

export function itemAttributes(item: InventoryItem): string[] {
  return ATTRIBUTE_ORDER.filter((k) => item.attributes[k]).map((k) => item.attributes[k] as string);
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

const CATEGORY_NOUNS: Record<InventoryCategory, [string, string]> = {
  kubernetes: ['cluster', 'clusters'],
  containers: ['container service', 'container services'],
  databases: ['database', 'databases'],
  load_balancers: ['load balancer', 'load balancers'],
};

export function categoryNoun(category: InventoryCategory, count: number): string {
  const [one, many] = CATEGORY_NOUNS[category];
  return `${count} ${count === 1 ? one : many}`;
}

/** "You have 3 clusters and 2 databases across 2 accounts." Clusters fold Kubernetes and container services together. */
export function summarySentence(summary: InventorySummary): string {
  const clusters = summary.counts.kubernetes + summary.counts.containers;
  const parts = [
    clusters > 0 ? `${clusters} ${clusters === 1 ? 'cluster' : 'clusters'}` : null,
    summary.counts.databases > 0 ? categoryNoun('databases', summary.counts.databases) : null,
    summary.counts.load_balancers > 0 ? categoryNoun('load_balancers', summary.counts.load_balancers) : null,
  ].filter((p): p is string => p !== null);
  const accounts = `${summary.accounts_scanned} ${summary.accounts_scanned === 1 ? 'account' : 'accounts'}`;
  if (parts.length === 0) return `Nothing found yet across ${accounts}.`;
  const list = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
  return `You have ${list} across ${accounts}.`;
}
