import { ExternalLink } from 'lucide-react';
import { cn } from '@/lib/utils';
import { InfraMeta } from '@/components/infra-meta';
import { PROVIDER_META, computeKindLabel, computeLabel, providerOf, regionOf } from '@/lib/cloud-providers';
import { Infrastructure } from '@/types/infrastructure';

export function InfraSummary({ infra }: { infra: Infrastructure }) {
  const meta = PROVIDER_META[providerOf(infra)];
  const details = [
    { label: meta.idLabel, value: infra.code, mono: true },
    { label: 'Region', value: regionOf(infra) ?? 'Not set', mono: true },
    { label: 'Compute', value: computeLabel(infra.compute_type), hint: computeKindLabel(infra.compute_type) },
    { label: 'Capacity', value: `${infra.max_cpu} vCPU · ${infra.max_memory} GB`, mono: true },
  ];

  return (
    <section aria-label="Infrastructure details" className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <InfraMeta infra={infra} showRegion={false} />
      </div>
      <dl className="grid grid-cols-2 gap-px bg-border md:grid-cols-4">
        {details.map(({ label, value, mono, hint }) => (
          <div key={label} className="min-w-0 bg-card px-4 py-3">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className={cn('mt-1 truncate text-sm text-foreground', mono && 'font-mono')} title={value}>
              {value}
            </dd>
            {hint && <dd className="mt-0.5 truncate text-xs text-muted-foreground">{hint}</dd>}
          </div>
        ))}
      </dl>

      {infra.environment?.alb_dns && (
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-border bg-surface-1 px-4 py-2.5">
          <span className="text-xs text-muted-foreground">Endpoint</span>
          {infra.is_mock ? (
            <span className="flex min-w-0 select-none items-center gap-2 break-all font-mono text-xs text-muted-foreground">
              {infra.environment.alb_dns} <span className="text-xs">(placeholder)</span>
            </span>
          ) : (
            <a href={`http://${infra.environment.alb_dns}`} target="_blank" rel="noopener noreferrer"
              className="flex min-w-0 items-center gap-1.5 break-all rounded-sm font-mono text-xs text-brand transition-colors hover:underline">
              {infra.environment.alb_dns} <ExternalLink className="size-3 shrink-0" />
            </a>
          )}
        </div>
      )}
    </section>
  );
}
