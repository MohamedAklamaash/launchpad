'use client';

import { AppMetricsRange, AppMetricsResponse, MetricSeriesName } from '@/types/application';
import { chartAvailability } from '@/lib/metric-reasons';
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
  const cpuMem = chartAvailability(unavailable, ['cpu_percent', 'memory_percent']);
  const latency = chartAvailability(unavailable, ['latency_p50_ms', 'latency_p95_ms']);
  const errors = chartAvailability(unavailable, ['http_4xx', 'http_5xx']);
  const requests = chartAvailability(unavailable, ['request_count']);
  const healthyTargets = chartAvailability(unavailable, ['healthy_targets']);
  const netIn = data.series.network_in_bytes ?? [];
  const netOut = data.series.network_out_bytes ?? [];
  const hasNetwork = netIn.length > 0 || netOut.length > 0;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
      <MetricChart
        title="CPU & Memory"
        unit="%"
        range={range}
        yDomain={[0, 100]}
        unavailableReason={cpuMem.reason}
        note={cpuMem.note}
        lines={[
          { key: 'cpu', name: 'CPU %', color: 'var(--chart-1)', points: cpu ?? [] },
          { key: 'mem', name: 'Memory %', color: 'var(--chart-2)', points: mem ?? [] },
        ]}
      />
      <MetricChart
        title="Requests"
        unit=" req"
        range={range}
        unavailableReason={requests.reason}
        lines={[{ key: 'req', name: 'Requests', color: 'var(--chart-1)', points: req ?? [] }]}
      />
      <MetricChart
        title="Latency"
        unit="ms"
        range={range}
        unavailableReason={latency.reason}
        lines={[
          { key: 'p50', name: 'p50', color: 'var(--chart-2)', points: p50 ?? [] },
          { key: 'p95', name: 'p95', color: 'var(--chart-1)', points: p95 ?? [] },
        ]}
      />
      <MetricChart
        title="4xx / 5xx"
        unit=""
        range={range}
        unavailableReason={errors.reason}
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
        unavailableReason={healthyTargets.reason}
        lines={[{ key: 'healthy', name: 'Healthy targets', color: 'var(--success)', points: healthy ?? [] }]}
      />
      {hasNetwork && (
        <MetricChart
          title="Network (bytes per period)"
          unit=" B"
          range={range}
          lines={[
            { key: 'in', name: 'In', color: 'var(--chart-1)', points: netIn },
            { key: 'out', name: 'Out', color: 'var(--chart-2)', points: netOut },
          ]}
        />
      )}
    </div>
  );
}
