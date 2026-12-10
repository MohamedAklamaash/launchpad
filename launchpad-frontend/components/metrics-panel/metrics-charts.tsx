'use client';

import { AppMetricsRange, AppMetricsResponse, MetricSeriesName } from '@/types/application';
import { unavailableMessage } from './describe-error';
import { MetricChart } from './metric-chart';

export function MetricsCharts({ data, range }: { data: AppMetricsResponse; range: AppMetricsRange }) {
  const cpu = data.series.cpu_percent;
  const mem = data.series.memory_percent;
  const req = data.series.request_count;
  const p50 = data.series.latency_p50_ms;
  const p95 = data.series.latency_p95_ms;
  const err4xx = data.series.http_4xx;
  const err5xx = data.series.http_5xx;
  const healthy = data.series.healthy_targets;

  const unavailable: Partial<Record<MetricSeriesName, string>> = data.unavailable ?? {};

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
      <MetricChart
        title="CPU & Memory"
        unit="%"
        range={range}
        yDomain={[0, 100]}
        unavailableReason={
          unavailable.cpu_percent || unavailable.memory_percent
            ? unavailableMessage(unavailable.cpu_percent ?? unavailable.memory_percent!)
            : undefined
        }
        lines={[
          { key: 'cpu', name: 'CPU %', color: 'var(--chart-1)', points: cpu ?? [] },
          { key: 'mem', name: 'Memory %', color: 'var(--chart-2)', points: mem ?? [] },
        ]}
      />
      <MetricChart
        title="Requests"
        unit=" req"
        range={range}
        unavailableReason={unavailable.request_count ? unavailableMessage(unavailable.request_count) : undefined}
        lines={[{ key: 'req', name: 'Requests', color: 'var(--chart-1)', points: req ?? [] }]}
      />
      <MetricChart
        title="Latency"
        unit="ms"
        range={range}
        unavailableReason={
          unavailable.latency_p50_ms || unavailable.latency_p95_ms
            ? unavailableMessage(unavailable.latency_p50_ms ?? unavailable.latency_p95_ms!)
            : undefined
        }
        lines={[
          { key: 'p50', name: 'p50', color: 'var(--chart-2)', points: p50 ?? [] },
          { key: 'p95', name: 'p95', color: 'var(--chart-1)', points: p95 ?? [] },
        ]}
      />
      <MetricChart
        title="4xx / 5xx"
        unit=""
        range={range}
        unavailableReason={
          unavailable.http_4xx || unavailable.http_5xx
            ? unavailableMessage(unavailable.http_4xx ?? unavailable.http_5xx!)
            : undefined
        }
        lines={[
          { key: 'e4', name: '4xx', color: 'var(--warning)', points: err4xx ?? [] },
          { key: 'e5', name: '5xx', color: 'var(--destructive)', points: err5xx ?? [] },
        ]}
      />
      <MetricChart
        title="Healthy targets"
        unit=""
        allowDecimals={false}
        range={range}
        unavailableReason={unavailable.healthy_targets ? unavailableMessage(unavailable.healthy_targets) : undefined}
        lines={[{ key: 'healthy', name: 'Healthy targets', color: 'var(--success)', points: healthy ?? [] }]}
      />
    </div>
  );
}
