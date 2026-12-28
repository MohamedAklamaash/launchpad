'use client';

import Link from 'next/link';
import { ExternalLink, ShieldCheck, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { FilterToggle } from '@/components/ui/data-table';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import { TONE_DOT } from '@/components/ui/status-badge';
import { CELL, HEAD_ROW, PlainHead, ROW, TABLE_SHELL } from '@/components/ui/data-table';
import { formatDailyShort, formatMonthlyShort, GROUP_LABEL, kindLabel, SEVERITY_LABEL, SEVERITY_TONE } from '@/lib/inventory';
import { cn } from '@/lib/utils';
import type { Finding, FindingGroup, FindingSeverity, InventoryFindings } from '@/types/inventory';
import type { InventoryFilters } from '../_lib/use-inventory';

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="rounded-lg border border-border bg-card px-4 py-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn('mt-1 font-mono text-xl tabular-nums text-foreground', tone)}>{value}</p>
    </div>
  );
}

/**
 * The Findings tab: every signal on every row, most severe first, with what to do and the one click
 * that does it (the console for an existing resource, the teardown flow for a Launchpad-managed one).
 */
export function FindingsTab({
  data,
  loading,
  filters,
  onChange,
  consoleLabel,
  infraId,
  canTeardown,
  onOpenItem,
}: {
  data: InventoryFindings | null;
  loading: boolean;
  filters: InventoryFilters;
  onChange: (patch: Partial<InventoryFilters>) => void;
  consoleLabel: string;
  infraId: string;
  /** Owners and admins only: the teardown flow deletes the whole infrastructure. */
  canTeardown: boolean;
  onOpenItem: (finding: Finding) => void;
}) {
  if (!data) {
    return (
      <div className="space-y-3" role="status" aria-busy="true" aria-label="Loading findings">
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  const s = data.summary;
  const severityOptions = [{ id: '', label: 'Any severity' }, ...data.severities.map((sev) => ({ id: sev, label: SEVERITY_LABEL[sev], count: s.by_severity[sev] }))];
  const groupOptions = [{ id: '', label: 'All' }, ...data.groups.map((g) => ({ id: g, label: GROUP_LABEL[g], count: s.by_group[g] }))];
  const filtered = filters.group !== null || filters.severity !== null;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Findings" value={s.total} />
        <Stat label="High severity" value={s.by_severity.high} tone={s.by_severity.high > 0 ? 'text-destructive' : undefined} />
        <Stat label="Public exposure" value={s.by_group.exposure} />
        <Stat label="Cost leaks" value={s.cost_leak_monthly_usd > 0 ? `${formatMonthlyShort(s.cost_leak_monthly_usd)}` : '$0'} tone={s.cost_leak_monthly_usd > 0 ? 'text-warning' : undefined} />
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
        <FilterToggle label="Finding type" options={groupOptions} value={filters.group ?? ''} onChange={(id) => onChange({ group: (id || null) as FindingGroup | null })} />
        <FilterToggle label="Severity" options={severityOptions} value={filters.severity ?? ''} onChange={(id) => onChange({ severity: (id || null) as FindingSeverity | null })} />
      </div>

      {data.findings.length === 0 ? (
        <EmptyState
          icon={ShieldCheck}
          title={filtered ? 'No findings match' : 'Nothing to flag'}
          description={filtered ? 'Nothing matches the type or severity picked.' : `Launchpad found no public exposure, cost leak, hygiene or version signal in ${data.regions_scanned.join(', ') || 'this account'}.`}
          action={filtered ? <Button variant="outline" onClick={() => onChange({ group: null, severity: null })}>Clear filters</Button> : undefined}
        />
      ) : (
        <div className={cn(TABLE_SHELL, 'overflow-x-auto')}>
          <table className="w-full text-sm">
            <thead>
              <tr className={HEAD_ROW}>
                <PlainHead>Severity</PlainHead>
                <PlainHead>Finding</PlainHead>
                <PlainHead className="hidden md:table-cell">What to do</PlainHead>
                <PlainHead className="hidden sm:table-cell text-right">Cost</PlainHead>
                <PlainHead className="text-right">
                  <span className="sr-only">Actions</span>
                </PlainHead>
              </tr>
            </thead>
            <tbody aria-busy={loading || undefined}>
              {data.findings.map((f) => (
                <tr key={f.id} className={cn(ROW, loading && 'opacity-60')}>
                  <td className={cn(CELL, 'whitespace-nowrap')}>
                    <span className="inline-flex items-center gap-1.5 text-xs font-medium">
                      <span className={cn('size-1.5 rounded-full', TONE_DOT[SEVERITY_TONE[f.severity]])} aria-hidden="true" />
                      {SEVERITY_LABEL[f.severity]}
                    </span>
                    <p className="mt-0.5 text-2xs text-muted-foreground">{GROUP_LABEL[f.group]}</p>
                  </td>
                  <td className={cn(CELL, 'max-w-[24rem]')}>
                    <button type="button" onClick={() => onOpenItem(f)} className="text-left font-medium text-foreground outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/60">
                      {f.title}
                    </button>
                    <p className="mt-0.5 truncate font-mono text-xs text-muted-foreground" title={f.item_id}>
                      {kindLabel(f.kind)} · {f.region ?? ''}{f.evidence ? ` · ${f.evidence}` : ''}
                    </p>
                  </td>
                  <td className={cn(CELL, 'hidden max-w-[26rem] text-xs text-muted-foreground md:table-cell')}>{f.remedy}</td>
                  <td className={cn(CELL, 'hidden text-right font-mono text-xs tabular-nums text-muted-foreground sm:table-cell')}>
                    {f.est_monthly_usd !== null && f.est_monthly_usd > 0 ? (
                      <span title={`${formatDailyShort(f.est_monthly_usd)} while it exists`}>{formatMonthlyShort(f.est_monthly_usd)}</span>
                    ) : (
                      <span className="text-faint">—</span>
                    )}
                  </td>
                  <td className={cn(CELL, 'text-right whitespace-nowrap')}>
                    {f.launchpad_managed && canTeardown ? (
                      <Link
                        href={`/dashboard/infrastructures/${f.launchpad_infra_id ?? infraId}?action=delete-everything`}
                        className={buttonVariants({ variant: 'ghost', size: 'sm' })}
                        aria-label={`Remove ${f.item_name} with the infrastructure`}
                      >
                        <Trash2 className="size-3.5" aria-hidden="true" />
                        Teardown
                      </Link>
                    ) : f.console_url ? (
                      <a
                        href={f.console_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={buttonVariants({ variant: 'ghost', size: 'sm' })}
                        aria-label={`Open ${f.item_name} in the ${consoleLabel}`}
                      >
                        <ExternalLink className="size-3.5" aria-hidden="true" />
                        Console
                      </a>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
