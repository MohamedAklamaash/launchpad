import { AppMetricsRange } from '@/types/application';

export const RANGES: { value: AppMetricsRange; label: string }[] = [
  { value: '1h', label: '1h' },
  { value: '6h', label: '6h' },
  { value: '24h', label: '24h' },
  { value: '7d', label: '7d' },
];

export const AUTO_REFRESH_MS = 30_000;
export const CHART_HEIGHT = 190;
