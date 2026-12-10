import { AppMetricsRange, MetricPoint } from '@/types/application';

export interface LineSpec {
  key: string;
  name: string;
  color: string;
  points: MetricPoint[];
}

export function toChartRows(lines: LineSpec[]): Record<string, number>[] {
  const rows = new Map<number, Record<string, number>>();
  for (const { key, points } of lines) {
    for (const p of points) {
      const t = Date.parse(p.t);
      if (Number.isNaN(t)) continue;
      const row = rows.get(t) ?? { t };
      row[key] = p.v;
      rows.set(t, row);
    }
  }
  return Array.from(rows.values()).sort((a, b) => a.t - b.t);
}

export function timeTick(range: AppMetricsRange) {
  return (t: number) => {
    const d = new Date(t);
    return range === '7d'
      ? d.toLocaleDateString([], { month: 'short', day: 'numeric' })
      : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  };
}

export function lastValue(points: MetricPoint[] | undefined): number | null {
  if (!points || points.length === 0) return null;
  return points[points.length - 1].v;
}
