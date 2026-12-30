'use client';

import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { ConnectSourceButton } from '@/components/connect-source-button';
import { SourceMark } from '@/components/source-mark';
import { useLocalFlag } from '@/lib/local-flag';
import { STATUS_LABEL, connectionStatus } from '@/lib/source-connections';
import { useSourceConnections } from '@/lib/use-source-connections';
import { useSourceProviders } from '@/lib/use-source-providers';
import { cn } from '@/lib/utils';

const SKIPPED_KEY = 'launchpad.connect-code-skipped';

/**
 * The step after "Connect a cloud account": where the code lives. It never blocks the checklist above
 * it; skipping hides it for this browser, and pasting a repository URL still works without any source.
 */
export function ConnectYourCode() {
  const providers = useSourceProviders();
  const { connections, reload } = useSourceConnections();
  const [skipped, setSkipped] = useLocalFlag(SKIPPED_KEY);
  if (skipped) return null;
  const anyConnected = (connections ?? []).length > 0;

  return (
    <section aria-labelledby="connect-code-title" className="rounded-lg border border-border bg-card">
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 pb-3 pt-4">
        <div className="min-w-0 max-w-prose space-y-1">
          <p className="eyebrow">Optional</p>
          <h2 id="connect-code-title" className="text-lg font-semibold text-foreground">Connect your code</h2>
          <p className="text-sm text-muted-foreground">
            Pick repositories from a list when you deploy. Without a connection you can still paste a repository URL.
          </p>
        </div>
        <Button type="button" variant="ghost" size="sm" onClick={() => setSkipped(true)}>
          {anyConnected ? 'Done' : 'Skip for now'}
        </Button>
      </div>
      {connections === null ? (
        <div role="status" aria-busy="true" aria-label="Loading connections" className="grid gap-px border-t border-border bg-border sm:grid-cols-3">
          {providers.map((p) => (
            <div key={p.id} className="bg-card px-4 py-3.5"><Skeleton className="h-14 w-full" /></div>
          ))}
        </div>
      ) : (
        <ul aria-label="Code sources" className={cn('grid gap-px border-t border-border bg-border', providers.length > 1 && 'sm:grid-cols-3')}>
          {providers.map((p) => {
            const connection = connections.find((c) => c.provider === p.id);
            const status = connectionStatus(connection, false);
            return (
              <li key={p.id} className="flex flex-col gap-3 bg-card px-4 py-3.5">
                <div className="flex items-center gap-2.5">
                  <SourceMark id={p.id} size={20} />
                  <span className="text-sm font-medium text-foreground">{p.label}</span>
                </div>
                <p className="min-h-4 text-xs text-muted-foreground">
                  {STATUS_LABEL[status]}
                  {connection?.account_label && <> · <span className="font-mono text-foreground">{connection.account_label}</span></>}
                </p>
                {!connection && <ConnectSourceButton provider={p} variant="outline" onConnected={() => void reload()} />}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
