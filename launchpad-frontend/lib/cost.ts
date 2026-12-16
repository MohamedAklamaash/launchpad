export interface CostItem {
  label: string;
  usd_per_day: number;
}

export interface CostEstimate {
  items: CostItem[];
  usd_per_day: number;
  usd_per_month: number;
  as_of?: string;
  basis?: string;
}

export interface RunningInfrastructure {
  infrastructure_id: string;
  name: string;
  provider: string;
  compute_type: string;
  simulated: boolean;
  usd_per_day: number;
}

const isNumber = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** The backend's estimate shape, tolerant of fields being absent (older deployments send none of it). */
export function parseCostEstimate(raw: unknown): CostEstimate | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const r = raw as Record<string, unknown>;
  if (!isNumber(r.usd_per_day)) return undefined;
  const items = Array.isArray(r.items)
    ? r.items.filter((i): i is CostItem => !!i && typeof (i as CostItem).label === 'string' && isNumber((i as CostItem).usd_per_day))
    : [];
  return {
    items,
    usd_per_day: r.usd_per_day,
    usd_per_month: isNumber(r.usd_per_month) ? r.usd_per_month : Math.round(r.usd_per_day * 30 * 100) / 100,
    as_of: typeof r.as_of === 'string' ? r.as_of : undefined,
    basis: typeof r.basis === 'string' ? r.basis : undefined,
  };
}

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 2 });
const usdWhole = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 0, maximumFractionDigits: 0 });

export const formatPerDay = (value: number): string => `${usd.format(value)}/day`;

export const formatPerMonth = (value: number): string => `${value >= 100 ? usdWhole.format(value) : usd.format(value)}/month`;

/** "2026-12-17" or a full ISO timestamp, as a readable date; anything else is returned as is. */
export function formatAsOf(asOf: string): string {
  const d = new Date(asOf);
  return Number.isNaN(d.getTime()) ? asOf : d.toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
}

/** Real infrastructures first, most expensive first; simulated ones last. */
export function sortRunning(rows: RunningInfrastructure[]): RunningInfrastructure[] {
  return [...rows].sort((a, b) => Number(a.simulated) - Number(b.simulated) || b.usd_per_day - a.usd_per_day || a.name.localeCompare(b.name));
}
