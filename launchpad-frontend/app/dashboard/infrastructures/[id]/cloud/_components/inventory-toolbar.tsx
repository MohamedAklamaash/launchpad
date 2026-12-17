'use client';

import { useState } from 'react';
import { MapPin, Plus, X } from 'lucide-react';
import { FilterToggle, TableSearch } from '@/components/ui/data-table';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { cn } from '@/lib/utils';
import type { Inventory, InventoryCategory } from '@/types/inventory';
import type { InventoryFilters, ManagedFilter } from '../_lib/use-inventory';

export function SectionTabs({
  inventory,
  value,
  onChange,
}: {
  inventory: Inventory;
  value: InventoryCategory;
  onChange: (category: InventoryCategory) => void;
}) {
  return (
    <div role="tablist" aria-label="Inventory sections" className="flex flex-wrap gap-1 border-b border-border">
      {inventory.sections.map((section) => {
        const active = section.category === value;
        const total = inventory.summary[section.category] ?? 0;
        return (
          <button
            key={section.category}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(section.category)}
            className={cn(
              'relative -mb-px inline-flex h-9 items-center gap-2 border-b-2 px-3 text-sm outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/60',
              active ? 'border-foreground text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {section.label}
            <span className={cn('font-mono text-2xs tabular-nums', active ? 'text-foreground/70' : 'text-faint')}>{total}</span>
            {section.denied && <span className="size-1.5 rounded-full bg-warning" aria-label="no access" />}
          </button>
        );
      })}
    </div>
  );
}

const MANAGED_OPTIONS: { id: ManagedFilter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'managed', label: 'Launchpad' },
  { id: 'existing', label: 'Existing' },
];

export function InventoryFiltersBar({
  inventory,
  filters,
  onChange,
}: {
  inventory: Inventory;
  filters: InventoryFilters;
  onChange: (patch: Partial<InventoryFilters>) => void;
}) {
  const [addingRegion, setAddingRegion] = useState(false);
  const scanned = inventory.regions_scanned;
  const addable = inventory.available_regions.filter((r) => !scanned.includes(r));
  const multiRegion = scanned.length > 1;

  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
      <TableSearch value={filters.q} onChange={(q) => onChange({ q })} label="Search inventory" placeholder="Search by name or id" />
      <FilterToggle label="Managed by" options={MANAGED_OPTIONS} value={filters.managed} onChange={(id) => onChange({ managed: id as ManagedFilter })} />
      {multiRegion && (
        <FilterToggle
          label="Region"
          options={[{ id: '', label: 'All regions' }, ...scanned.map((r) => ({ id: r, label: r }))]}
          value={filters.region ?? ''}
          onChange={(id) => onChange({ region: id || null })}
        />
      )}
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground sm:ml-auto">
        <MapPin className="size-3" aria-hidden="true" />
        <span>Looked in</span>
        {scanned.map((region) => {
          const removable = filters.extraRegions.includes(region);
          return (
            <span key={region} className="inline-flex items-center gap-1 rounded-sm border border-border bg-surface-1 px-1.5 py-px font-mono">
              {region}
              {removable && (
                <button
                  type="button"
                  aria-label={`Stop scanning ${region}`}
                  onClick={() => onChange({ extraRegions: filters.extraRegions.filter((r) => r !== region), region: filters.region === region ? null : filters.region })}
                  className="rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60"
                >
                  <X className="size-3" aria-hidden="true" />
                </button>
              )}
            </span>
          );
        })}
        {addable.length > 0 && !addingRegion && (
          <button
            type="button"
            onClick={() => setAddingRegion(true)}
            className="inline-flex items-center gap-1 rounded-sm px-1 text-xs text-brand outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            <Plus className="size-3" aria-hidden="true" />
            Add region
          </button>
        )}
        {addingRegion && (
          <Select
            onValueChange={(region) => {
              setAddingRegion(false);
              if (typeof region === 'string' && region) onChange({ extraRegions: [...filters.extraRegions, region] });
            }}
          >
            <SelectTrigger aria-label="Region to add" className="h-7 w-44 text-xs">
              <SelectValue placeholder="Pick a region" />
            </SelectTrigger>
            <SelectContent>
              {addable.map((region) => (
                <SelectItem key={region} value={region} className="font-mono text-xs">
                  {region}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </div>
    </div>
  );
}

export function Pager({ page, total, size, onPage }: { page: number; total: number; size: number; onPage: (page: number) => void }) {
  if (total <= size) return null;
  const pages = Math.ceil(total / size);
  const from = (page - 1) * size + 1;
  const to = Math.min(page * size, total);
  return (
    <nav aria-label="Inventory pages" className="flex items-center justify-between text-xs text-muted-foreground">
      <span className="font-mono tabular-nums">
        {from}–{to} of {total}
      </span>
      <div className="flex gap-1">
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
          className="rounded-sm border border-border px-2 py-1 outline-none hover:text-foreground disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-ring/60"
        >
          Previous
        </button>
        <button
          type="button"
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
          className="rounded-sm border border-border px-2 py-1 outline-none hover:text-foreground disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-ring/60"
        >
          Next
        </button>
      </div>
    </nav>
  );
}
