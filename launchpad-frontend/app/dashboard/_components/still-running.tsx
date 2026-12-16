'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Skeleton } from '@/components/ui/skeleton';
import { infrastructureOpsApi } from '@/lib/api/infrastructure-ops';
import { computeLabel } from '@/lib/cloud-providers';
import { formatAsOf, formatPerDay, formatPerMonth, sortRunning } from '@/lib/cost';
import { adapterFor } from '@/lib/providers';
import type { RunningCosts } from '@/types/infrastructure';

/** What is still running and what it costs per day. Simulated (demo) infrastructures are listed but not counted. */
export function StillRunning() {
  const [costs, setCosts] = useState<RunningCosts | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    infrastructureOpsApi.getRunningCosts()
      .then((c) => { if (!cancelled) setCosts(c); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  if (failed) return <p className="px-4 py-3 text-xs text-muted-foreground">Could not load what is running. Reload to try again.</p>;
  if (!costs) {
    return (
      <div role="status" aria-busy="true" aria-label="Loading costs" className="space-y-2 px-4 py-3">
        <Skeleton className="h-6 w-32" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-full" />
      </div>
    );
  }

  const rows = sortRunning(costs.infrastructures);
  return (
    <div>
      <div className="px-4 py-3">
        <p className="tabular font-display text-xl font-semibold tracking-tight text-foreground">{formatPerDay(costs.usd_per_day)}</p>
        <p className="tabular text-xs text-muted-foreground">~{formatPerMonth(costs.usd_per_month)}, list-price estimate{costs.as_of ? ` as of ${formatAsOf(costs.as_of)}` : ''}. Simulated infrastructure is not counted.</p>
      </div>
      {rows.length > 0 && (
        <ul className="divide-y divide-border border-t border-border">
          {rows.map((r) => (
            <li key={r.infrastructure_id}>
              <Link
                href={`/dashboard/infrastructures/${r.infrastructure_id}`}
                className="flex items-center justify-between gap-3 px-4 py-2.5 text-sm transition-colors hover:bg-surface-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
              >
                <span className="min-w-0">
                  <span className="block truncate text-foreground">{r.name}</span>
                  <span className="block truncate text-xs text-muted-foreground">{adapterFor(r.provider).label} · {computeLabel(r.compute_type)}</span>
                </span>
                <span className="tabular shrink-0 text-xs text-muted-foreground">
                  {r.simulated ? 'Simulated' : <span className="text-foreground">{formatPerDay(r.usd_per_day)}</span>}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
