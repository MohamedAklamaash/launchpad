import Link from 'next/link';
import { Plus } from 'lucide-react';
import { InfraMeta } from '@/components/infra-meta';
import { ProviderMark } from '@/components/provider-mark';
import { MockChip } from '@/components/ui/mock-chip';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge, TONE_DOT, statusTone } from '@/components/ui/status-badge';
import { providerOf } from '@/lib/cloud-providers';
import { cn } from '@/lib/utils';
import type { Infrastructure } from '@/types/infrastructure';

const CARD =
  'group relative flex min-h-36 flex-col overflow-hidden rounded-lg border border-border bg-card p-4 outline-none transition-[border-color,translate] duration-(--duration-base) ease-(--ease-out-expo) hover:border-hairline-strong focus-visible:ring-2 focus-visible:ring-ring/60 motion-safe:hover:-translate-y-px';

export function InfraCard({ infra, appCount }: { infra: Infrastructure; appCount: number | null }) {
  const waiting = infra.status === 'PENDING' && !infra.is_cloud_authenticated;
  return (
    <Link href={`/dashboard/infrastructures/${infra.id}`} className={CARD}>
      <span aria-hidden="true" className={cn('absolute inset-y-0 left-0 w-0.5 opacity-80', TONE_DOT[statusTone(infra.status)])} />
      <div className="flex items-start gap-3">
        <ProviderMark provider={providerOf(infra)} size={32} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="truncate font-display text-[0.9375rem] font-semibold text-foreground">{infra.name}</h3>
            {infra.is_mock && <MockChip />}
          </div>
          <p className="mt-0.5 truncate font-mono text-xs text-muted-foreground">{infra.code}</p>
        </div>
        <StatusBadge status={infra.status} className="shrink-0 pt-0.5" />
      </div>
      <InfraMeta infra={infra} className="mt-4" />
      <div className="mt-auto flex items-center justify-between gap-3 border-t border-border pt-3 text-xs text-muted-foreground">
        {waiting ? (
          <span className="text-warning">Waiting for the onboarding script</span>
        ) : (
          <span>
            {appCount === null ? <Skeleton className="inline-block h-3 w-12 align-middle" /> : `${appCount} app${appCount === 1 ? '' : 's'}`}
          </span>
        )}
        <span className="font-mono tabular-nums">
          {infra.max_cpu} vCPU · {infra.max_memory} GB
        </span>
      </div>
    </Link>
  );
}

export function AddInfraCard({ clouds }: { clouds: string }) {
  return (
    <Link
      href="/dashboard/infrastructures/new"
      className="group flex min-h-36 flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border p-4 text-center text-sm text-muted-foreground outline-none transition-colors hover:border-hairline-strong hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60"
    >
      <span className="flex size-8 items-center justify-center rounded-md border border-border bg-surface-1 transition-colors group-hover:border-hairline-strong">
        <Plus className="size-4" aria-hidden="true" />
      </span>
      <span className="font-medium">Add infrastructure</span>
      {clouds && <span className="text-xs">{clouds}</span>}
    </Link>
  );
}

export function InfraCardSkeleton() {
  return (
    <div className="flex min-h-36 flex-col rounded-lg border border-border bg-card p-4">
      <div className="flex items-start gap-3">
        <Skeleton className="size-8 rounded-md" />
        <div className="flex-1 space-y-2">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-3 w-24" />
        </div>
      </div>
      <Skeleton className="mt-4 h-3 w-48" />
      <Skeleton className="mt-auto h-3 w-full" />
    </div>
  );
}
