'use client';

import { useState } from 'react';
import { Download, MapPin, Network, Plus, ShieldAlert, X } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button-variants';
import { FilterToggle, TableSearch } from '@/components/ui/data-table';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { flagLabel, kindLabel } from '@/lib/inventory';
import { cn } from '@/lib/utils';
import type { Inventory, InventoryCategory } from '@/types/inventory';
import type { InventoryFilters, InventoryView, ManagedFilter } from '../_lib/use-inventory';

const TAB =
  'relative -mb-px inline-flex h-9 shrink-0 items-center gap-2 border-b-2 px-3 text-sm outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/60';

export function SectionTabs({
  inventory,
  view,
  category,
  onChange,
}: {
  inventory: Inventory;
  view: InventoryView;
  category: InventoryCategory;
  onChange: (patch: { view: InventoryView; category?: InventoryCategory }) => void;
}) {
  const findings = inventory.findings_summary;
  const findingsTone = findings.by_severity.high > 0 ? 'bg-destructive' : findings.by_severity.medium > 0 ? 'bg-warning' : 'bg-success';
  return (
    <div role="tablist" aria-label="Inventory sections" className="flex gap-1 overflow-x-auto border-b border-border [scrollbar-width:thin]">
      {inventory.sections.map((section) => {
        const active = view === 'inventory' && section.category === category;
        const total = inventory.summary[section.category] ?? 0;
        return (
          <button
            key={section.category}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange({ view: 'inventory', category: section.category })}
            className={cn(TAB, active ? 'border-foreground text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground', section.unsupported && 'text-faint')}
            title={section.unsupported ? 'Not listed for this provider yet' : undefined}
          >
            {section.label}
            <span className={cn('font-mono text-2xs tabular-nums', active ? 'text-foreground/70' : 'text-faint')}>{section.unsupported ? '–' : total}</span>
            {section.denied && <span className="size-1.5 rounded-full bg-warning" aria-label="no access" />}
          </button>
        );
      })}
      <span className="mx-1 my-2 w-px shrink-0 bg-border" aria-hidden="true" />
      <button
        type="button"
        role="tab"
        aria-selected={view === 'findings'}
        onClick={() => onChange({ view: 'findings' })}
        className={cn(TAB, view === 'findings' ? 'border-foreground text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground')}
      >
        <ShieldAlert className="size-3.5" aria-hidden="true" />
        Findings
        <span className={cn('font-mono text-2xs tabular-nums', view === 'findings' ? 'text-foreground/70' : 'text-faint')}>{findings.total}</span>
        {findings.total > 0 && <span className={cn('size-1.5 rounded-full', findingsTone)} aria-label={`${findings.by_severity.high} high severity`} />}
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={view === 'topology'}
        onClick={() => onChange({ view: 'topology' })}
        className={cn(TAB, view === 'topology' ? 'border-foreground text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground')}
      >
        <Network className="size-3.5" aria-hidden="true" />
        Topology
      </button>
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
  onExport,
  exporting,
}: {
  inventory: Inventory;
  filters: InventoryFilters;
  onChange: (patch: Partial<InventoryFilters>) => void;
  onExport: (format: 'csv' | 'json') => void;
  exporting: boolean;
}) {
  const section = inventory.sections.find((s) => s.category === filters.category);
  const kinds = section?.kinds ?? [];
  const flagsInSection = (section?.flags ?? 0) > 0;
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
      <TableSearch value={filters.q} onChange={(q) => onChange({ q })} label="Search inventory" placeholder="Search name, id, tag or CIDR" />
      <FilterToggle label="Managed by" options={MANAGED_OPTIONS} value={filters.managed} onChange={(id) => onChange({ managed: id as ManagedFilter })} />
      {kinds.length > 1 && (
        <Select value={filters.kind ?? '__all'} onValueChange={(kind) => onChange({ kind: kind === '__all' ? null : kind })}>
          <SelectTrigger aria-label="Resource kind" className="h-8 w-48 text-xs">
            <SelectValue placeholder="All kinds" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all" className="text-xs">All kinds</SelectItem>
            {kinds.map((kind) => (
              <SelectItem key={kind} value={kind} className="text-xs">
                {kindLabel(kind)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      {(flagsInSection || filters.flag) && (
        <Select value={filters.flag ?? '__all'} onValueChange={(flag) => onChange({ flag: flag === '__all' ? null : flag })}>
          <SelectTrigger aria-label="Signal" className="h-8 w-48 text-xs">
            <SelectValue placeholder="Any signal" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all" className="text-xs">Any signal</SelectItem>
            {FLAG_OPTIONS.map((flag) => (
              <SelectItem key={flag} value={flag} className="text-xs">
                {flagLabel(flag).label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      {filters.relatedTo && (
        <button
          type="button"
          onClick={() => onChange({ relatedTo: null })}
          className="inline-flex h-8 items-center gap-1 rounded-sm border border-brand/30 bg-brand-soft px-2 font-mono text-xs text-brand outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/60"
          aria-label={`Stop filtering by ${filters.relatedTo}`}
        >
          in {filters.relatedTo}
          <X className="size-3" aria-hidden="true" />
        </button>
      )}
      <div className="flex items-center gap-2 sm:ml-auto">
        <RegionChips inventory={inventory} filters={filters} onChange={onChange} />
        <DropdownMenu>
          <DropdownMenuTrigger className={buttonVariants({ variant: 'outline', size: 'sm' })} disabled={exporting} aria-label="Export">
            <Download className="size-3.5" aria-hidden="true" />
            {exporting ? 'Exporting' : 'Export'}
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => onExport('csv')}>CSV of the filtered rows</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onExport('json')}>JSON of the filtered rows</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  );
}

const FLAG_OPTIONS = [
  'open_to_world', 'public_database', 'public_bucket', 'public_instance', 'internet_facing', 'public_subnet', 'open_web',
  'idle_nat', 'no_healthy_targets', 'unattached_ip', 'unattached_volume', 'stopped_with_volumes',
  'unencrypted', 'no_backups', 'no_flow_logs', 'no_retention', 'untagged', 'no_versioning', 'single_az', 'eol_version', 'eol_soon',
];

export function RegionChips({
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
    <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground" role="group" aria-label="Regions">
      <MapPin className="size-3" aria-hidden="true" />
      <span>Looked in</span>
      {multiRegion && (
        <button
          type="button"
          aria-pressed={filters.region === null}
          onClick={() => onChange({ region: null })}
          className={cn('rounded-sm border px-1.5 py-px font-mono outline-none focus-visible:ring-2 focus-visible:ring-ring/60', filters.region === null ? 'border-foreground text-foreground' : 'border-border')}
        >
          all
        </button>
      )}
      {scanned.map((region) => {
        const removable = filters.extraRegions.includes(region);
        const selected = filters.region === region;
        return (
          <span key={region} className={cn('inline-flex items-center gap-1 rounded-sm border bg-surface-1 px-1.5 py-px font-mono', selected ? 'border-foreground text-foreground' : 'border-border')}>
            {multiRegion ? (
              <button type="button" aria-pressed={selected} onClick={() => onChange({ region: selected ? null : region })} className="outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                {region}
              </button>
            ) : (
              region
            )}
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
