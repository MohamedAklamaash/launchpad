'use client';

import { useMemo } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AppMetricsRange } from '@/types/application';
import { CHART_HEIGHT } from './constants';
import { LineSpec, timeTick, toChartRows } from './chart-data';
import { ChartTooltip } from './chart-tooltip';

export function MetricChart({ title, unit, lines, range, yDomain, unavailableReason, allowDecimals = true }: {
  title: string;
  unit: string;
  lines: LineSpec[];
  range: AppMetricsRange;
  yDomain?: [number, number];
  allowDecimals?: boolean;
  unavailableReason?: string;
}) {
  const data = useMemo(() => toChartRows(lines), [lines]);
  const hasData = data.length > 0;
  const showLegend = lines.length > 1;

  return (
    <div className="rounded-lg border border-border bg-surface-1 p-3">
      <p className="text-xs font-medium text-foreground mb-2">{title}</p>
      {unavailableReason ? (
        <div style={{ height: CHART_HEIGHT }} className="flex items-center justify-center px-4 text-center">
          <p className="text-xs text-muted-foreground">{unavailableReason}</p>
        </div>
      ) : !hasData ? (
        <div style={{ height: CHART_HEIGHT }} className="flex items-center justify-center">
          <p className="text-xs text-muted-foreground">No traffic in this window</p>
        </div>
      ) : (
        <ResponsiveContainer width="100%" height={CHART_HEIGHT}>
          <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--hairline)" vertical={false} />
            <XAxis
              dataKey="t"
              type="number"
              scale="time"
              domain={['dataMin', 'dataMax']}
              tickFormatter={timeTick(range)}
              tick={{ fontSize: 10, fill: 'var(--muted-foreground)' }}
              axisLine={{ stroke: 'var(--hairline)' }}
              tickLine={false}
              minTickGap={32}
            />
            <YAxis
              domain={yDomain ?? [0, 'auto']}
              allowDecimals={allowDecimals}
              tick={{ fontSize: 10, fill: 'var(--muted-foreground)' }}
              axisLine={false}
              tickLine={false}
              width={44}
            />
            <Tooltip content={<ChartTooltip unit={unit} />} />
            {showLegend && (
              <Legend wrapperStyle={{ fontSize: 11 }} iconType="plainline" iconSize={10} />
            )}
            {lines.map((l) => (
              <Line
                key={l.key}
                type="monotone"
                dataKey={l.key}
                name={l.name}
                stroke={l.color}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
                connectNulls
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}
