import Link from 'next/link';
import { Plus } from 'lucide-react';
import { InfraMeta } from '@/components/infra-meta';
import { ProviderMark } from '@/components/provider-mark';
import { StatusRail } from '@/components/ui/data-table';
import { MockChip } from '@/components/ui/mock-chip';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { providerOf } from '@/lib/cloud-providers';
import type { Infrastructure } from '@/types/infrastructure';

/**
 * The overview's infrastructure list: one bordered row per infrastructure (docs/UI_STANDARDS.md,
 * "Lists are bordered tables, never grids of cards"). Name and identity line on the left, apps,
 * capacity and status on the right; the status rail on the leading edge pairs with the badge.
 */
export function InfraRows({
  items,
  appCountOf,
  addHref,
  addHint,
}: {
  items: Infrastructure[];
  appCountOf: (id: string) => number | null;
  addHref?: string;
  addHint?: string;
}) {
  return (
    <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
      {items.map((infra) => {
        const waiting = infra.status === 'PENDING' && !infra.is_cloud_authenticated;
        const apps = appCountOf(infra.id);
        return (
          <li key={infra.id} className="relative">
            <StatusRail status={infra.status} />
            <Link
              href={`/dashboard/infrastructures/${infra.id}`}
              className="flex items-center gap-3 px-4 py-3 outline-none transition-colors hover:bg-surface-1 focus-visible:bg-surface-1 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
            >
              <ProviderMark provider={providerOf(infra)} size={24} />
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                  <span className="truncate text-sm font-medium text-foreground">{infra.name}</span>
                  {infra.is_mock && <MockChip />}
                  <span className="truncate font-mono text-xs text-muted-foreground">{infra.code}</span>
                </span>
                <InfraMeta infra={infra} className="mt-0.5" />
                {waiting && <span className="mt-0.5 block text-xs text-warning">Waiting for the onboarding script</span>}
              </span>
              <span className="hidden shrink-0 text-right text-xs text-muted-foreground sm:block">
                {apps === null ? <Skeleton className="inline-block h-3 w-12 align-middle" /> : `${apps} app${apps === 1 ? '' : 's'}`}
                <span className="mt-0.5 block font-mono tabular-nums">
                  {infra.max_cpu} vCPU · {infra.max_memory} GB
                </span>
              </span>
              <StatusBadge status={infra.status} className="w-24 shrink-0 justify-end" />
            </Link>
          </li>
        );
      })}
      {addHref && (
        <li>
          <Link
            href={addHref}
            className="flex items-center gap-3 px-4 py-3 text-sm text-muted-foreground outline-none transition-colors hover:bg-surface-1 hover:text-foreground focus-visible:bg-surface-1 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
          >
            <span className="flex size-6 items-center justify-center rounded-md border border-dashed border-border">
              <Plus className="size-3.5" aria-hidden="true" />
            </span>
            <span className="font-medium">Add infrastructure</span>
            {addHint && <span className="hidden truncate text-xs sm:inline">{addHint}</span>}
          </Link>
        </li>
      )}
    </ul>
  );
}

export function InfraRowsSkeleton() {
  return (
    <div className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
      {Array.from({ length: 3 }).map((_, i) => (
        <div key={i} className="flex items-center gap-3 px-4 py-3">
          <Skeleton className="size-6 rounded-md" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-3 w-56" />
          </div>
          <Skeleton className="h-3 w-16" />
        </div>
      ))}
    </div>
  );
}
