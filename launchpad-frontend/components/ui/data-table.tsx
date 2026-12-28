'use client';

import { useMemo, useState } from 'react';
import Link from 'next/link';
import { ArrowDown, ArrowUp, ChevronsUpDown, Search } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { TONE_DOT, statusTone } from '@/components/ui/status-badge';
import { cn } from '@/lib/utils';

export type SortDir = 'asc' | 'desc';
export interface SortState<K extends string> {
  key: K;
  dir: SortDir;
}

export function useTableControls<T, K extends string>(
  rows: T[],
  opts: { searchText: (row: T) => string; compare: Record<K, (a: T, b: T) => number>; initial: SortState<K> },
) {
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<SortState<K>>(opts.initial);
  const { searchText, compare } = opts;

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = q ? rows.filter((r) => searchText(r).toLowerCase().includes(q)) : rows;
    const cmp = compare[sort.key];
    const sign = sort.dir === 'asc' ? 1 : -1;
    return [...filtered].sort((a, b) => sign * cmp(a, b));
  }, [rows, query, sort, searchText, compare]);

  const toggleSort = (key: K) =>
    setSort((s) => (s.key === key ? { key, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: 'asc' }));

  return { query, setQuery, sort, toggleSort, visible };
}

export function SortableHead<K extends string>({
  label,
  column,
  sort,
  onSort,
  className,
}: {
  label: string;
  column: K;
  sort: SortState<K>;
  onSort: (key: K) => void;
  className?: string;
}) {
  const active = sort.key === column;
  const Icon = !active ? ChevronsUpDown : sort.dir === 'asc' ? ArrowUp : ArrowDown;
  return (
    <th
      scope="col"
      aria-sort={active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
      className={cn('h-9 px-4 text-left align-middle text-xs font-medium text-muted-foreground', className)}
    >
      <button
        type="button"
        onClick={() => onSort(column)}
        className={cn(
          '-mx-1.5 inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60',
          active && 'text-foreground',
        )}
      >
        {label}
        <Icon className={cn('size-3', !active && 'opacity-50')} aria-hidden="true" />
      </button>
    </th>
  );
}

export function PlainHead({ children, className }: { children?: React.ReactNode; className?: string }) {
  return (
    <th scope="col" className={cn('h-9 px-4 text-left align-middle text-xs font-medium text-muted-foreground', className)}>
      {children}
    </th>
  );
}

export function TableSearch({
  value,
  onChange,
  label,
  placeholder,
  className,
}: {
  value: string;
  onChange: (v: string) => void;
  label: string;
  placeholder: string;
  className?: string;
}) {
  return (
    <div className={cn('relative w-full sm:max-w-xs', className)}>
      <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
      <Input
        type="search"
        aria-label={label}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="pl-8"
      />
    </div>
  );
}

export function RowLink({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) {
  return (
    <Link
      href={href}
      className={cn(
        'rounded-sm font-medium text-foreground outline-none after:absolute after:inset-0 focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-ring/60',
        className,
      )}
    >
      {children}
    </Link>
  );
}

export const TABLE_SHELL = 'relative overflow-hidden rounded-lg border border-border bg-card shadow-card';
export const HEAD_ROW = 'border-b border-border bg-surface-1';
export const ROW = 'relative border-b border-border transition-colors duration-(--duration-fast) last:border-0 hover:bg-surface-1';
export const CELL = 'px-4 py-3 align-middle';

export function StatusRail({ status }: { status?: string | null }) {
  return <span aria-hidden="true" className={cn('absolute inset-y-2 left-0 w-0.5 rounded-r-full', TONE_DOT[statusTone(status)])} />;
}

export interface FilterOption {
  id: string;
  label: string;
  icon?: React.ReactNode;
  count?: number;
}

export function FilterToggle({
  label,
  options,
  value,
  onChange,
  className,
}: {
  label: string;
  options: FilterOption[];
  value: string;
  onChange: (id: string) => void;
  className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={cn('flex max-w-full flex-wrap gap-0.5 rounded-md border border-border bg-surface-1 p-0.5', className)}>
      {options.map((o) => (
        <button
          key={o.id || 'all'}
          type="button"
          aria-pressed={value === o.id}
          onClick={() => onChange(o.id)}
          className="inline-flex h-6 items-center gap-1.5 rounded-sm px-2 text-xs text-muted-foreground outline-none transition-[color,background-color,box-shadow] duration-(--duration-fast) hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60 aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-raised"
        >
          {o.icon}
          {o.label}
          {o.count !== undefined && <span className="font-mono text-2xs tabular-nums text-muted-foreground">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function TableSkeleton({ rows = 4, label }: { rows?: number; label: string }) {
  return (
    <div className={cn(TABLE_SHELL, 'divide-y divide-border')} role="status" aria-busy="true" aria-label={label}>
      <div className="h-9 bg-surface-1" />
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="flex items-center gap-4 px-4 py-3.5">
          <Skeleton className="h-4 w-36" />
          <Skeleton className="hidden h-3 w-40 sm:block" />
          <Skeleton className="ml-auto h-3 w-16" />
        </div>
      ))}
    </div>
  );
}

export function NoMatches({ onClear, colSpan }: { onClear: () => void; colSpan: number }) {
  return (
    <tr>
      <td colSpan={colSpan} className="px-4 py-10 text-center text-sm text-muted-foreground">
        Nothing matches these filters.{' '}
        <button type="button" onClick={onClear} className="rounded-sm text-brand underline-offset-4 hover:underline">
          Clear filters
        </button>
      </td>
    </tr>
  );
}
