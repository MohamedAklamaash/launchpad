import { Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { CostEstimateLine } from '@/components/cost-estimate';
import { APP_STATE_LABEL, formatPerDay, formatPerMonth } from '@/lib/cost';
import type { InfraCostHints } from '@/lib/use-cost-hints';

/** The always-on cost, and for a real infrastructure that has sat unused, the way to stop paying for it. */
export function CostHints({
  hints,
  simulated,
  canDelete,
  onDeleteEverything,
}: {
  hints: InfraCostHints | null;
  simulated: boolean;
  canDelete: boolean;
  onDeleteEverything: () => void;
}) {
  if (!hints?.estimate) return null;
  const { estimate, idle } = hints;
  return (
    <>
      {idle?.idle && !simulated && (
        <Notice
          tone="warning"
          title="This infrastructure looks unused"
          action={
            canDelete ? (
              <Button size="sm" variant="outline" onClick={onDeleteEverything} className="border-destructive/40 bg-background text-destructive hover:bg-destructive/10 hover:text-destructive">
                <Trash2 className="size-3.5" aria-hidden="true" /> Delete everything
              </Button>
            ) : undefined
          }
        >
          It costs about <span className="tabular text-foreground">{formatPerDay(estimate.usd_per_day)}</span> and has had no deploy for{' '}
          {idle.idle_days} day{idle.idle_days === 1 ? '' : 's'}. Delete everything removes it and stops the charges.
        </Notice>
      )}
      <section aria-label="Estimated cost" className="rounded-lg border border-border bg-card px-4 py-3">
        <CostEstimateLine estimate={estimate} />
        {estimate.apps && estimate.apps.length > 0 && (
          <ul aria-label="Estimated cost per application" className="mt-2 divide-y divide-border rounded-md border border-border bg-surface-1 text-xs">
            {estimate.apps.map((app) => (
              <li key={app.id} className="flex items-baseline justify-between gap-3 px-3 py-1.5">
                <span className="min-w-0 break-words text-foreground">
                  {app.name}
                  {app.state !== 'running' && <span className="text-muted-foreground"> ({APP_STATE_LABEL[app.state]})</span>}
                </span>
                <span className="tabular shrink-0 text-muted-foreground">about {formatPerMonth(app.usd_per_month)}</span>
              </li>
            ))}
          </ul>
        )}
        {simulated && <p className="mt-1 text-xs text-muted-foreground">Simulated: nothing is billed.</p>}
      </section>
    </>
  );
}
