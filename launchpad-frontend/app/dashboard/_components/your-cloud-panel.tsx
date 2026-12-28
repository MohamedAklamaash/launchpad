'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { Skeleton } from '@/components/ui/skeleton';
import { summarySentence } from '@/lib/inventory';
import type { Infrastructure } from '@/types/infrastructure';
import type { InventorySummary } from '@/types/inventory';

export function useInventorySummary(enabled: boolean) {
  const [summary, setSummary] = useState<InventorySummary | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading');
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    infrastructureApi
      .getInventorySummary()
      .then((data) => {
        if (!live) return;
        setSummary(data);
        setState('ready');
      })
      .catch(() => live && setState('failed'));
    return () => {
      live = false;
    };
  }, [enabled]);
  return { summary, state };
}

function Tile({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="bg-card px-4 py-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      {value === null ? (
        <Skeleton className="mt-1.5 h-5 w-8" />
      ) : (
        <p className="mt-0.5 font-display text-xl font-semibold tabular-nums tracking-tight text-foreground">{value}</p>
      )}
    </div>
  );
}

/**
 * The Overview card: what already exists across the organization's connected accounts, from the
 * cached inventories. It never reads a cloud account itself; accounts not read yet are linked.
 */
export function YourCloudPanel({ infrastructures }: { infrastructures: Infrastructure[] }) {
  const connected = infrastructures.filter((i) => i.is_cloud_authenticated && !i.exited_at);
  const { summary, state } = useInventorySummary(connected.length > 0);
  if (connected.length === 0 || state === 'failed') return null;

  const unscanned = summary ? connected.filter((i) => summary.accounts_unscanned.includes(i.id)) : [];
  const firstUnscanned = unscanned[0];
  const counts = summary?.counts ?? null;

  return (
    <section aria-labelledby="your-cloud-title" className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <h2 id="your-cloud-title" className="text-sm font-medium text-foreground">
          Your cloud
        </h2>
        {summary?.simulated && (
          <span className="rounded-sm border border-border px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-muted-foreground" title="Simulated inventory: demo mode">
            Simulated
          </span>
        )}
      </div>
      <div className="grid grid-cols-2 gap-px bg-border sm:grid-cols-4">
        <Tile label="Networks" value={counts ? (counts.networks ?? 0) : null} />
        <Tile label="Clusters" value={counts ? counts.kubernetes + counts.containers : null} />
        <Tile label="Databases" value={counts ? counts.databases : null} />
        <Tile label="Findings" value={summary ? summary.findings.total : null} />
      </div>
      <div className="space-y-1.5 border-t border-border px-4 py-3 text-xs text-muted-foreground">
        {summary ? (
          <>
            <p>
              {summary.accounts_scanned > 0 ? summarySentence(summary) : 'No account has been read yet.'}
              {summary.accounts_scanned > 0 && summary.launchpad_managed > 0
                ? ` Launchpad manages ${summary.launchpad_managed}; the rest were already there.`
                : ''}
              {summary.accounts_scanned > 0 && summary.findings.total > 0
                ? ` ${summary.findings.total} findings${summary.findings.high > 0 ? `, ${summary.findings.high} high severity` : ''}${
                    summary.findings.cost_leak_monthly_usd > 0 ? `, about $${Math.round(summary.findings.cost_leak_monthly_usd)} a month in likely waste` : ''
                  }.`
                : ''}
            </p>
            {firstUnscanned && (
              <p>
                {unscanned.length === 1 ? '1 account not read yet.' : `${unscanned.length} accounts not read yet.`}{' '}
                <Link href={`/dashboard/infrastructures/${firstUnscanned.id}/cloud`} className="rounded-sm text-brand underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                  Read {firstUnscanned.name}
                </Link>
              </p>
            )}
          </>
        ) : (
          <Skeleton className="h-3 w-3/4" />
        )}
      </div>
    </section>
  );
}
