export interface CostItem {
  label: string;
  usd_per_day: number;
}

export type AppCostState = 'running' | 'sleeping' | 'not_deployed';

export interface CostEstimate {
  items: CostItem[];
  usd_per_day: number;
  usd_per_month: number;
  as_of?: string;
  basis?: string;
  region?: string;
  price_region?: string;
  assumptions?: string[];
  apps?: AppCost[];
}

/** One application's share, with the sizing and sleep assumptions behind it. */
export interface AppCost extends CostEstimate {
  id: string;
  name: string;
  state: AppCostState;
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
  const estimate: CostEstimate = {
    items,
    usd_per_day: r.usd_per_day,
    usd_per_month: isNumber(r.usd_per_month) ? r.usd_per_month : Math.round(r.usd_per_day * 30 * 100) / 100,
    as_of: typeof r.as_of === 'string' ? r.as_of : undefined,
    basis: typeof r.basis === 'string' ? r.basis : undefined,
  };
  if (typeof r.region === 'string' && r.region) estimate.region = r.region;
  if (typeof r.price_region === 'string' && r.price_region) estimate.price_region = r.price_region;
  const assumptions = Array.isArray(r.assumptions) ? r.assumptions.filter((a): a is string => typeof a === 'string') : [];
  if (assumptions.length > 0) estimate.assumptions = assumptions;
  if (Array.isArray(r.apps)) estimate.apps = parseAppCosts(r.apps, estimate);
  return estimate;
}

const STATES: AppCostState[] = ['running', 'sleeping', 'not_deployed'];

export const APP_STATE_LABEL: Record<AppCostState, string> = { running: 'running', sleeping: 'sleeping', not_deployed: 'not deployed yet' };

/** Per-application estimates; each inherits the dating and price region of the infrastructure's. */
function parseAppCosts(raw: unknown[], parent: CostEstimate): AppCost[] {
  return raw.flatMap((a) => {
    const estimate = parseCostEstimate(a);
    const r = a as Record<string, unknown>;
    if (!estimate || typeof r.id !== 'string' || typeof r.name !== 'string' || !STATES.includes(r.state as AppCostState)) return [];
    return [{
      ...estimate, id: r.id, name: r.name, state: r.state as AppCostState,
      as_of: parent.as_of, basis: parent.basis, region: parent.region, price_region: parent.price_region,
      assumptions: [...(estimate.assumptions ?? []), ...(parent.assumptions ?? [])],
    }];
  });
}

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 2 });
const usdWhole = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 0, maximumFractionDigits: 0 });

/** "Prices for us-east-1" or, when the infrastructure sits elsewhere, "Prices for us-east-1; yours is eu-west-1". */
export function priceRegionNote(e: Pick<CostEstimate, 'region' | 'price_region'>): string | undefined {
  if (!e.price_region) return undefined;
  return e.region && e.region !== e.price_region ? `Prices for ${e.price_region}; yours is ${e.region}` : `Prices for ${e.price_region}`;
}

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
