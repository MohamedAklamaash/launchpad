import { ExternalLink } from 'lucide-react';
import { howToFor } from '@/lib/source-howto';
import type { SourceConnect } from '@/lib/source-providers';

/** The numbered steps to create a token at one source, from the how-to registry; the server address typed so far picks the link. */
export function SourceTokenHowTo({ id, label, connect, baseUrl }: { id: string; label: string; connect: SourceConnect; baseUrl: string }) {
  const how = howToFor(id, label, connect, baseUrl);
  return (
    <div className="space-y-3 text-sm">
      <p className="font-medium text-foreground">Create the token at {label}</p>
      <ol aria-label={`How to create a ${label} token`} className="space-y-2.5">
        {how.steps.map((s) => (
          <li key={s.n} className="flex gap-3">
            <span aria-hidden="true" className="mt-px flex size-5 shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-2xs tabular-nums text-muted-foreground">
              {s.n}
            </span>
            <div className="min-w-0 flex-1 text-muted-foreground">
              <p>
                {s.before}
                {s.hasLink && (
                  <a href={how.link.href} target="_blank" rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-sm font-medium text-foreground underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                    {how.link.label}
                    <ExternalLink className="size-3" aria-hidden="true" />
                    <span className="sr-only">(opens in a new tab)</span>
                  </a>
                )}
                {s.after}
              </p>
              {s.scopes && (
                <ul className="mt-1.5 space-y-1">
                  {how.scopes.map((sc) => (
                    <li key={sc.name}>
                      <span className="font-mono text-xs text-foreground">{sc.name}</span>
                      {sc.why && <span className="text-xs"> {sc.why}</span>}
                    </li>
                  ))}
                </ul>
              )}
              {s.scopes && how.readOnly && <p className="mt-1.5 text-xs">{how.readOnly}</p>}
            </div>
          </li>
        ))}
      </ol>
      {how.also && <p className="text-xs text-muted-foreground">{how.also}</p>}
      <p className="text-xs text-muted-foreground">{how.safety}</p>
    </div>
  );
}
