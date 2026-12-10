'use client';

export function ChartTooltip({ active, payload, label, unit }: {
  active?: boolean;
  payload?: { dataKey: string; name: string; value: number; color: string }[];
  label?: number;
  unit: string;
}) {
  if (!active || !payload?.length || label === undefined) return null;
  return (
    <div className="rounded-lg border border-border bg-popover px-2.5 py-2 shadow-popover">
      <p className="text-xs text-muted-foreground mb-1">{new Date(label).toLocaleString()}</p>
      {payload.map((p) => (
        <p key={p.dataKey} className="flex items-center gap-1.5 text-xs">
          <span className="w-2 h-2 rounded-full shrink-0" style={{ background: p.color }} />
          <span className="text-muted-foreground">{p.name}</span>
          <span className="font-mono text-foreground ml-auto">
            {typeof p.value === 'number' ? (unit === '%' ? p.value.toFixed(1) : Math.round(p.value)) : p.value}
            {unit}
          </span>
        </p>
      ))}
    </div>
  );
}
