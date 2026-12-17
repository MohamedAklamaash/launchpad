'use client';

import { ExternalLink } from 'lucide-react';
import { RelativeTime } from '@/components/ui/relative-time';
import { Skeleton } from '@/components/ui/skeleton';
import { TONE_DOT } from '@/components/ui/status-badge';
import { CELL, HEAD_ROW, PlainHead, ROW, TABLE_SHELL } from '@/components/ui/data-table';
import { formatMonthlyShort, inventoryStatusTone, itemAttributes, itemCounts } from '@/lib/inventory';
import { cn } from '@/lib/utils';
import type { InventoryItem } from '@/types/inventory';

const TEXT: Record<string, string> = {
  success: 'text-success',
  brand: 'text-brand',
  warning: 'text-warning',
  destructive: 'text-destructive',
  muted: 'text-muted-foreground',
};

function ItemStatus({ item }: { item: InventoryItem }) {
  if (item.access === 'limited') {
    return <span className="text-xs text-muted-foreground">Listed, details need more access</span>;
  }
  const s = inventoryStatusTone(item.status);
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-xs font-medium', TEXT[s.tone])}>
      <span className={cn('size-1.5 rounded-full', TONE_DOT[s.tone], s.pulse && 'animate-pulse')} aria-hidden="true" />
      {s.label}
    </span>
  );
}

function ManagedChip({ managed }: { managed: boolean }) {
  return managed ? (
    <span className="rounded-sm border border-brand/30 bg-brand-soft px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-brand" title="Created and managed by Launchpad">
      Launchpad
    </span>
  ) : (
    <span className="rounded-sm border border-border px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-muted-foreground" title="Already in your account; Launchpad only lists it">
      Existing
    </span>
  );
}

export function InventoryTable({
  items,
  consoleLabel,
  loading,
}: {
  items: InventoryItem[];
  /** "AWS console", "Google Cloud console", from the provider adapter. */
  consoleLabel: string;
  loading: boolean;
}) {
  return (
    <div className={TABLE_SHELL}>
      <table className="w-full text-sm">
        <thead>
          <tr className={HEAD_ROW}>
            <PlainHead>Name</PlainHead>
            <PlainHead>Status</PlainHead>
            <PlainHead className="hidden md:table-cell">Details</PlainHead>
            <PlainHead className="hidden sm:table-cell">Region</PlainHead>
            <PlainHead className="hidden lg:table-cell">Created</PlainHead>
            <PlainHead className="text-right">Est. cost</PlainHead>
            <PlainHead className="text-right">
              <span className="sr-only">Console</span>
            </PlainHead>
          </tr>
        </thead>
        <tbody aria-busy={loading || undefined}>
          {loading && items.length === 0
            ? Array.from({ length: 4 }).map((_, i) => (
                <tr key={i} className={ROW}>
                  <td className={CELL} colSpan={7}>
                    <Skeleton className="h-4 w-1/3" />
                    <Skeleton className="mt-2 h-3 w-1/2" />
                  </td>
                </tr>
              ))
            : items.map((item) => {
                const details = [...(item.version ? [`v${item.version}`] : []), ...itemAttributes(item), ...itemCounts(item)];
                const cost = formatMonthlyShort(item.est_monthly_usd);
                return (
                  <tr key={item.id} className={cn(ROW, loading && 'opacity-60')}>
                    <td className={cn(CELL, 'max-w-[18rem]')}>
                      <div className="flex items-center gap-2">
                        <span className="truncate font-medium text-foreground">{item.name}</span>
                        <ManagedChip managed={item.launchpad_managed} />
                      </div>
                      <p className="mt-0.5 truncate font-mono text-xs text-muted-foreground" title={item.id}>
                        {item.id}
                      </p>
                    </td>
                    <td className={CELL}>
                      <ItemStatus item={item} />
                    </td>
                    <td className={cn(CELL, 'hidden text-xs text-muted-foreground md:table-cell')}>
                      {details.length > 0 ? details.join(' · ') : <span className="text-faint">No details</span>}
                    </td>
                    <td className={cn(CELL, 'hidden font-mono text-xs text-muted-foreground sm:table-cell')}>{item.region ?? '—'}</td>
                    <td className={cn(CELL, 'hidden text-xs text-muted-foreground lg:table-cell')}>
                      {item.created_at ? <RelativeTime value={item.created_at} /> : '—'}
                    </td>
                    <td className={cn(CELL, 'text-right font-mono text-xs tabular-nums text-muted-foreground')}>
                      {cost ? (
                        <span title={item.cost_note ?? undefined}>{cost}</span>
                      ) : (
                        <span className="text-faint" title={item.cost_note ?? 'Depends on size and usage'}>
                          varies
                        </span>
                      )}
                    </td>
                    <td className={cn(CELL, 'text-right')}>
                      {item.console_url && (
                        <a
                          href={item.console_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          aria-label={`Open ${item.name} in the ${consoleLabel}`}
                          className="inline-flex size-7 items-center justify-center rounded-sm text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60"
                        >
                          <ExternalLink className="size-3.5" aria-hidden="true" />
                        </a>
                      )}
                    </td>
                  </tr>
                );
              })}
        </tbody>
      </table>
    </div>
  );
}
