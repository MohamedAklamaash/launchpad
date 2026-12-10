import { ExternalLink } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Infrastructure } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
import { computeEndpoint, computeLabel, regionOf } from '@/lib/cloud-providers';

export function InfraSummary({ infra }: { infra: Infrastructure }) {
  const adapter = adapterFor(infra.cloud_provider);
  const endpoint = computeEndpoint(infra.compute_type);
  const details = [
    { label: adapter.idLabel, value: infra.code, mono: true },
    { label: 'Region', value: regionOf(infra) ?? 'Not set', mono: true },
    { label: 'Compute', value: computeLabel(infra.compute_type) },
    { label: 'Max CPU', value: `${infra.max_cpu} vCPU`, mono: true },
    { label: 'Max memory', value: `${infra.max_memory} GB`, mono: true },
  ];

  return (
    <>
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border max-md:[&>div:last-child:nth-child(odd)]:col-span-2 md:grid-cols-5">
        {details.map(({ label, value, mono }) => (
          <div key={label} className="bg-card px-4 py-3">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className={cn('mt-1 truncate text-sm text-foreground', mono && 'font-mono')}>{value}</dd>
          </div>
        ))}
      </dl>

      {infra.environment?.alb_dns && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-surface-1 px-4 py-3">
          <span className="text-xs text-muted-foreground">{endpoint.label}</span>
          {infra.is_mock ? (
            <span className="flex cursor-not-allowed select-none items-center gap-2 break-all font-mono text-xs text-muted-foreground">
              {infra.environment.alb_dns} <span className="text-xs">(placeholder)</span>
            </span>
          ) : (
            <a href={`${endpoint.scheme}://${infra.environment.alb_dns}`} target="_blank" rel="noopener noreferrer"
              className="flex items-center gap-1.5 break-all rounded-sm font-mono text-xs text-brand transition-colors hover:underline">
              {infra.environment.alb_dns} <ExternalLink className="size-3 shrink-0" />
            </a>
          )}
        </div>
      )}
    </>
  );
}
