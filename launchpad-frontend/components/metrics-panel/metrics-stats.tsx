'use client';

import { useMemo } from 'react';
import { AppMetricsResponse, MetricSeriesName } from '@/types/application';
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

  return (
    <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mb-3">
      <StatCard label="CPU" value={unavailable.cpu_percent ? '—' : currentCpu !== null ? `${currentCpu.toFixed(1)}%` : '—'} unavailable={!!unavailable.cpu_percent} />
      <StatCard label="Memory" value={unavailable.memory_percent ? '—' : currentMem !== null ? `${currentMem.toFixed(1)}%` : '—'} unavailable={!!unavailable.memory_percent} />
      <StatCard label="Req / min" value={reqPerMin !== null ? reqPerMin.toFixed(1) : '—'} />
      <StatCard label="p95 latency" value={currentP95 !== null ? `${Math.round(currentP95)}ms` : '—'} />
      <StatCard label="5xx rate" value={errorRate5xx !== null ? `${errorRate5xx.toFixed(1)}%` : '—'} />
    </div>
  );
}
