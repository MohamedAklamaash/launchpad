'use client';

import { Button } from '@/components/ui/button';
import { ConnectSourceButton } from '@/components/connect-source-button';
import { SourceMark } from '@/components/source-mark';
import type { SourceListingError } from '@/lib/api/sources';
import { RECONNECT_CODES, type SourceProviderCap } from '@/lib/source-providers';

/** One source that failed to list: what it said, and the one next click. The other sources still list. */
export function SourceErrorRow({
  error,
  provider,
  retrying,
  onRetry,
}: {
  error: SourceListingError;
  provider: SourceProviderCap | undefined;
  retrying: boolean;
  onRetry: () => void;
}) {
  const needsReconnect = RECONNECT_CODES.has(error.code) && provider;
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md border border-warning/40 bg-warning-soft px-3 py-2 text-xs text-foreground">
      <SourceMark id={error.source} size={16} />
      <span className="min-w-0 flex-1">
        <span className="font-medium">{error.source_label}:</span> {error.error}
      </span>
      {needsReconnect ? (
        <ConnectSourceButton provider={provider} reconnect variant="outline" onConnected={onRetry} />
      ) : (
        <Button type="button" size="sm" variant="outline" disabled={retrying} onClick={onRetry}>
          {retrying ? 'Retrying…' : `Retry ${error.source_label}`}
        </Button>
      )}
    </li>
  );
}

/** No source is connected: say what the picker needs, and offer each way in. */
export function NoSourcesState({ providers, onConnected }: { providers: SourceProviderCap[]; onConnected: () => void }) {
  return (
    <div className="space-y-3 rounded-md border border-dashed border-border px-4 py-5">
      <div className="space-y-1">
        <p className="text-sm font-medium text-foreground">No code source is connected</p>
        <p className="text-xs text-muted-foreground">
          Connect the place your repositories live to pick one from a list. You can also paste a repository URL below.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        {providers.map((p) => (
          <ConnectSourceButton key={p.id} provider={p} variant="outline" size="default" showMark onConnected={onConnected} />
        ))}
      </div>
    </div>
  );
}
