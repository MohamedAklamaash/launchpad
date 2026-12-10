'use client';

import type { ResolvedScript } from '@/lib/onboarding-scripts';

export function ScriptSourceLinks({ script }: { script: ResolvedScript }) {
  return (
    <div className="space-y-1.5">
      {script.locationIsUrl ? (
        <a href={script.location} target="_blank" rel="noopener noreferrer" className="inline-block text-xs text-muted-foreground transition-colors hover:text-foreground">
          View script source
        </a>
      ) : (
        <p className="font-mono text-xs text-muted-foreground">Local path: {script.location}</p>
      )}
      {script.inspectFirstInvocation && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer transition-colors hover:text-foreground">Download and read the script first</summary>
          <pre className="mt-1.5 overflow-x-auto whitespace-pre rounded-md border border-border bg-surface-1 px-3 py-2.5 font-mono text-xs text-foreground">{script.inspectFirstInvocation}</pre>
        </details>
      )}
    </div>
  );
}
