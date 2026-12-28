'use client';

import { ExternalLink } from 'lucide-react';
import { RelativeTime } from '@/components/ui/relative-time';
import { Skeleton } from '@/components/ui/skeleton';
import { TONE_DOT } from '@/components/ui/status-badge';
import { CELL, HEAD_ROW, PlainHead, ROW, SortableHead, TABLE_SHELL } from '@/components/ui/data-table';
import type { SortState } from '@/components/ui/data-table';
import { flagLabel, formatMonthlyShort, inventoryStatusTone, itemAttributes, itemCounts, kindLabel, SEVERITY_TONE, worstSeverity } from '@/lib/inventory';
import { cn } from '@/lib/utils';
import type { InventoryItem } from '@/types/inventory';

const TEXT: Record<string, string> = {
  success: 'text-success',
  brand: 'text-brand',
  warning: 'text-warning',
  destructive: 'text-destructive',
  muted: 'text-muted-foreground',
};

export type InventorySortKey = 'name' | 'status' | 'kind' | 'region' | 'created_at' | 'est_monthly_usd' | 'flags';

export function ItemStatus({ item }: { item: InventoryItem }) {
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

export function ManagedChip({ managed }: { managed: boolean }) {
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

/** The row's SRE signals as hairline chips, worst first, at most three plus a "+n". */
export function FlagChips({ flags, max = 3 }: { flags: string[]; max?: number }) {
  if (flags.length === 0) return null;
  const rank = ['high', 'medium', 'low', 'info'];
  const sorted = [...flags].sort((a, b) => rank.indexOf(flagLabel(a).severity) - rank.indexOf(flagLabel(b).severity));
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      {sorted.slice(0, max).map((flag) => {
        const f = flagLabel(flag);
        return (
          <span key={flag} className="inline-flex items-center gap-1 rounded-sm border border-border px-1.5 py-px text-[0.6875rem] leading-4 text-muted-foreground" title={`${f.severity} severity`}>
            <span className={cn('size-1.5 rounded-full', TONE_DOT[SEVERITY_TONE[f.severity]])} aria-hidden="true" />
            {f.label}
          </span>
        );
      })}
      {sorted.length > max && <span className="font-mono text-2xs text-faint">+{sorted.length - max}</span>}
    </span>
  );
}

export function sortStateFrom(sort: string | null): SortState<InventorySortKey> {
  if (!sort) return { key: 'name', dir: 'asc' };
  const desc = sort.startsWith('-');
  return { key: (desc ? sort.slice(1) : sort) as InventorySortKey, dir: desc ? 'desc' : 'asc' };
}

export function InventoryTable({
  items,
  consoleLabel,
  loading,
  sort,
  onSort,
  onSelect,
  selectedId,
}: {
  items: InventoryItem[];
  /** "AWS console", "Google Cloud console", from the provider adapter. */
  consoleLabel: string;
  loading: boolean;
  sort: string | null;
  onSort: (sort: string) => void;
  onSelect: (item: InventoryItem) => void;
  selectedId?: string | null;
}) {
  const state = sortStateFrom(sort);
  const toggle = (key: InventorySortKey) => {
    const next = state.key === key && state.dir === 'asc' ? `-${key}` : key;
    onSort(next);
  };
  return (
    <div className={cn(TABLE_SHELL, 'overflow-x-auto')}>
      <table className="w-full text-sm">
        <thead>
          <tr className={HEAD_ROW}>
            <SortableHead label="Name" column="name" sort={state} onSort={toggle} />
            <SortableHead label="Status" column="status" sort={state} onSort={toggle} />
            <PlainHead className="hidden md:table-cell">Details</PlainHead>
            <SortableHead label="Signals" column="flags" sort={state} onSort={toggle} className="hidden lg:table-cell" />
            <SortableHead label="Region" column="region" sort={state} onSort={toggle} className="hidden sm:table-cell" />
            <SortableHead label="Created" column="created_at" sort={state} onSort={toggle} className="hidden xl:table-cell" />
            <SortableHead label="Est. cost" column="est_monthly_usd" sort={state} onSort={toggle} className="text-right [&>button]:ml-auto" />
            <PlainHead className="text-right">
              <span className="sr-only">Console</span>
            </PlainHead>
          </tr>
        </thead>
        <tbody aria-busy={loading || undefined}>
          {loading && items.length === 0
            ? Array.from({ length: 4 }).map((_, i) => (
                <tr key={i} className={ROW}>
                  <td className={CELL} colSpan={8}>
                    <Skeleton className="h-4 w-1/3" />
                    <Skeleton className="mt-2 h-3 w-1/2" />
                  </td>
                </tr>
              ))
            : items.map((item) => {
                const details = [kindLabel(item.kind), ...(item.version ? [`v${item.version}`] : []), ...itemAttributes(item), ...itemCounts(item)];
                const cost = formatMonthlyShort(item.est_monthly_usd);
                const worst = worstSeverity(item.flags);
                return (
                  <tr
                    key={item.id}
                    className={cn(ROW, 'cursor-pointer', loading && 'opacity-60', selectedId === item.id && 'bg-surface-1')}
                    onClick={() => onSelect(item)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelect(item);
                      }
                    }}
                    tabIndex={0}
                    aria-label={`${item.name}, ${kindLabel(item.kind)}${worst ? `, ${worst} severity signal` : ''}`}
                  >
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
                    <td className={cn(CELL, 'hidden max-w-[22rem] text-xs text-muted-foreground md:table-cell')}>
                      <span className="line-clamp-2">{details.join(' · ')}</span>
                    </td>
                    <td className={cn(CELL, 'hidden lg:table-cell')}>
                      {item.flags.length > 0 ? <FlagChips flags={item.flags} /> : <span className="text-xs text-faint">None</span>}
                    </td>
                    <td className={cn(CELL, 'hidden font-mono text-xs text-muted-foreground sm:table-cell')}>{item.region ?? '—'}</td>
                    <td className={cn(CELL, 'hidden text-xs text-muted-foreground xl:table-cell')}>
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
                          onClick={(e) => e.stopPropagation()}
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
