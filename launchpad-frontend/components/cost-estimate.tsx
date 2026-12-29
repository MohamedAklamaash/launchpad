import { formatAsOf, formatPerDay, formatPerMonth, priceRegionNote, type CostEstimate } from '@/lib/cost';

/**
 * "About $X/day (~$Y/month) while it exists", the line items on expand, and the honest footnote:
 * a list-price estimate with its date. Provider-neutral; the numbers come from the backend.
 * `monthly` leads with the month instead ("About $Y/month in your account") for one application.
 */
export function CostEstimateLine({ estimate, className, monthly }: { estimate: CostEstimate; className?: string; monthly?: boolean }) {
  const regionNote = priceRegionNote(estimate);
  return (
    <div className={className}>
      {monthly ? (
        <p className="tabular text-sm text-foreground">
          About <span className="font-medium">{formatPerMonth(estimate.usd_per_month)}</span>{' '}
          <span className="text-muted-foreground">(~{formatPerDay(estimate.usd_per_day)})</span> in your account
        </p>
      ) : (
        <p className="tabular text-sm text-foreground">
          About <span className="font-medium">{formatPerDay(estimate.usd_per_day)}</span>{' '}
          <span className="text-muted-foreground">(~{formatPerMonth(estimate.usd_per_month)})</span>{' '}
          while it exists
        </p>
      )}
      {regionNote && <p className="mt-0.5 text-xs text-muted-foreground">Estimate, not a bill. {regionNote}.</p>}
      <details className="group mt-1">
        <summary className="inline-block cursor-pointer select-none rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
          What this includes
        </summary>
        <div className="mt-1.5 space-y-1.5 text-xs text-muted-foreground">
          {estimate.items.length > 0 && (
            <ul className="divide-y divide-border rounded-md border border-border bg-surface-1">
              {estimate.items.map((item, i) => (
                <li key={`${item.label}:${i}`} className="flex items-baseline justify-between gap-3 px-3 py-1.5">
                  <span className="min-w-0 break-words text-foreground">{item.label}</span>
                  <span className="tabular shrink-0">{formatPerDay(item.usd_per_day)}</span>
                </li>
              ))}
            </ul>
          )}
          {estimate.assumptions && (
            <ul className="list-disc space-y-0.5 pl-4">
              {estimate.assumptions.map((note) => <li key={note}>{note}</li>)}
            </ul>
          )}
          <p>
            A list-price estimate{estimate.as_of ? ` as of ${formatAsOf(estimate.as_of)}` : ''}. Your cloud bill is the truth.
            {estimate.basis ? ` ${estimate.basis}` : ''}
          </p>
        </div>
      </details>
    </div>
  );
}
