'use client';

import { useState } from 'react';
import { InfraMeta } from '@/components/infra-meta';
import { ProviderMark } from '@/components/provider-mark';
import { MockChip } from '@/components/ui/mock-chip';
import { RelativeTime } from '@/components/ui/relative-time';
import { STATUS_RANK, StatusBadge } from '@/components/ui/status-badge';
import {
  CELL,
  NoMatches,
  PlainHead,
  ROW,
  RowLink,
  SortableHead,
  TABLE_SHELL,
  TableSearch,
  useTableControls,
} from '@/components/ui/data-table';
import { adapterFor, computeLabel, providerOf, regionOf } from '@/lib/cloud-providers';
import type { Infrastructure } from '@/types/infrastructure';

type Key = 'name' | 'status' | 'created';

const COMPARE: Record<Key, (a: Infrastructure, b: Infrastructure) => number> = {
  name: (a, b) => a.name.localeCompare(b.name),
  status: (a, b) => (STATUS_RANK[a.status] ?? 99) - (STATUS_RANK[b.status] ?? 99) || a.name.localeCompare(b.name),
  created: (a, b) => Date.parse(a.created_at) - Date.parse(b.created_at),
};

const searchText = (i: Infrastructure) =>
  [i.name, i.code, adapterFor(providerOf(i)).label, computeLabel(i.compute_type), regionOf(i) ?? '', i.status].join(' ');

export function InfrastructureTable({ items }: { items: Infrastructure[] }) {
  const [cloud, setCloud] = useState<string>('');
  const clouds = [...new Set(items.map(providerOf))];
  const rows = cloud ? items.filter((i) => providerOf(i) === cloud) : items;
  const t = useTableControls<Infrastructure, Key>(rows, { searchText, compare: COMPARE, initial: { key: 'name', dir: 'asc' } });

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <TableSearch value={t.query} onChange={t.setQuery} label="Search infrastructure" placeholder="Search name, account, region" />
        {clouds.length > 1 && (
          <div role="group" aria-label="Filter by cloud" className="flex flex-wrap gap-1">
            {['', ...clouds].map((c) => (
              <button
                key={c || 'all'}
                type="button"
                aria-pressed={cloud === c}
                onClick={() => setCloud(c)}
                className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border px-2.5 text-xs text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60 aria-pressed:border-hairline-strong aria-pressed:bg-muted aria-pressed:text-foreground"
              >
                {c && <ProviderMark provider={providerOf({ cloud_provider: c })} size={14} />}
                {c ? adapterFor(providerOf({ cloud_provider: c })).label : 'All clouds'}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className={TABLE_SHELL}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">Infrastructure, {t.visible.length} shown</caption>
            <thead className="border-b border-border bg-surface-1">
              <tr>
                <SortableHead label="Name" column="name" sort={t.sort} onSort={t.toggleSort} />
                <PlainHead className="hidden md:table-cell">Cloud</PlainHead>
                <SortableHead label="Status" column="status" sort={t.sort} onSort={t.toggleSort} className="hidden sm:table-cell" />
                <PlainHead className="hidden lg:table-cell">Capacity</PlainHead>
                <SortableHead label="Created" column="created" sort={t.sort} onSort={t.toggleSort} className="hidden sm:table-cell" />
              </tr>
            </thead>
            <tbody>
              {t.visible.length === 0 ? (
                <NoMatches colSpan={5} onClear={() => { t.setQuery(''); setCloud(''); }} />
              ) : (
                t.visible.map((infra) => (
                  <tr key={infra.id} className={ROW}>
                    <td className={CELL}>
                      <div className="flex min-w-0 items-center gap-3">
                        <ProviderMark provider={providerOf(infra)} size={28} />
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <RowLink href={`/dashboard/infrastructures/${infra.id}`} className="truncate">
                              {infra.name}
                            </RowLink>
                            {infra.is_mock && <MockChip />}
                            <StatusBadge status={infra.status} className="sm:hidden" />
                          </div>
                          <p className="mt-0.5 max-w-[18rem] truncate font-mono text-xs text-muted-foreground">{infra.code}</p>
                          <InfraMeta infra={infra} className="mt-1 md:hidden" />
                          {infra.status === 'PENDING' && !infra.is_cloud_authenticated && (
                            <p className="mt-1 text-xs text-warning">Waiting for the onboarding script</p>
                          )}
                        </div>
                      </div>
                    </td>
                    <td className={`${CELL} hidden md:table-cell`}>
                      <InfraMeta infra={infra} />
                    </td>
                    <td className={`${CELL} hidden sm:table-cell`}>
                      <StatusBadge status={infra.status} />
                    </td>
                    <td className={`${CELL} hidden whitespace-nowrap font-mono text-xs text-muted-foreground lg:table-cell`}>
                      {infra.max_cpu} vCPU · {infra.max_memory} GB
                    </td>
                    <td className={`${CELL} hidden whitespace-nowrap text-xs text-muted-foreground sm:table-cell`}>
                      <RelativeTime value={infra.created_at} />
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
