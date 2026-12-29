'use client';

import { useMemo } from 'react';
import { AppMetricsResponse, MetricSeriesName } from '@/types/application';
import { unavailableMessage } from '@/lib/metric-reasons';
import { lastValue } from './chart-data';
import { StatCard } from './stat-card';

export function MetricsStats({ data }: { data: AppMetricsResponse }) {
  const cpu = data.series.cpu_percent;
  const mem = data.series.memory_percent;
  const req = data.series.request_count;
  const p95 = data.series.latency_p95_ms;
  const err5xx = data.series.http_5xx;

  const currentCpu = lastValue(cpu);
  const currentMem = lastValue(mem);
  const currentP95 = lastValue(p95);
  const reqPerMin = useMemo(() => {
    const v = lastValue(req);
    if (v === null) return null;
    return (v * 60) / data.period_seconds;
  }, [req, data]);
  const errorRate5xx = useMemo(() => {
    const total = lastValue(req);
    const errs = lastValue(err5xx);
    if (errs === null) return null;
    if (!total) return errs > 0 ? 100 : 0;
    return (errs / total) * 100;
  }, [req, err5xx]);

  const unavailable: Partial<Record<MetricSeriesName, string>> = data.unavailable ?? {};
  const card = (label: string, key: MetricSeriesName, value: number | null, format: (v: number) => string) => {
    const reason = unavailable[key];
    return (
      <StatCard
        label={label}
        value={reason || value === null ? '—' : format(value)}
        unavailable={!!reason}
        title={reason ? unavailableMessage(reason) : undefined}
      />
    );
  };

  return (
    <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mb-3">
      {card('CPU', 'cpu_percent', currentCpu, (v) => `${v.toFixed(1)}%`)}
      {card('Memory', 'memory_percent', currentMem, (v) => `${v.toFixed(1)}%`)}
      {card('Req / min', 'request_count', reqPerMin, (v) => v.toFixed(1))}
      {card('p95 latency', 'latency_p95_ms', currentP95, (v) => `${Math.round(v)}ms`)}
      {card('5xx rate', 'http_5xx', errorRate5xx, (v) => `${v.toFixed(1)}%`)}
    </div>
  );
}
