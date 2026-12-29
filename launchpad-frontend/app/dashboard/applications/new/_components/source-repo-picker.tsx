'use client';

import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { describeApiError } from '@/lib/api-error';
import type { GithubRepository } from '@/lib/api/github';
import { sourcesApi, type SourceConnection } from '@/lib/api/sources';
import type { SourceProviderCap } from '@/lib/source-providers';
import { ConnectSourceDialog } from './connect-source-dialog';
import { RepoPicker } from './repo-picker';

interface Props {
  provider: SourceProviderCap;
  selected: string | null;
  onSelect: (repo: GithubRepository) => void;
  onUnavailable: (reason: string) => void;
}

const RECONNECT_CODES = new Set(['source_not_connected', 'source_token_invalid']);

/** Repository list for a token-connected provider: asks for the token first when there is none. */
export function SourceRepoPicker({ provider, selected, onSelect, onUnavailable }: Props) {
  const [connection, setConnection] = useState<SourceConnection | null | undefined>(undefined);
  const [needsConnect, setNeedsConnect] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    let live = true;
    sourcesApi
      .connections()
      .then((list) => live && setConnection(list.find((c) => c.provider === provider.id) ?? null))
      .catch(() => live && setConnection(null));
    return () => {
      live = false;
    };
  }, [provider.id, generation]);

  const fetchRepos = useCallback((q: string) => sourcesApi.listRepositories(provider.id, q), [provider.id]);

  const handleUnavailable = (reason: string, code?: string) => {
    if (code && RECONNECT_CODES.has(code)) setNeedsConnect(reason);
    else onUnavailable(reason);
  };

  const disconnect = async () => {
    if (!connection) return;
    try {
      await sourcesApi.disconnect(provider.id, connection.base_url);
      setNeedsConnect(`${provider.label} is disconnected.`);
      setGeneration((g) => g + 1);
    } catch (err: unknown) {
      toast.error(describeApiError(err, `Could not disconnect ${provider.label}.`).message);
    }
  };

  if (connection === undefined) return null;
  const connect = provider.connect;
  const showList = needsConnect === null && connection !== null;

  return (
    <div className="space-y-3">
      {!showList && (
        <Notice tone="info" title={`Connect ${provider.label} to list your repositories`}
          action={connect && <Button type="button" size="sm" onClick={() => setDialogOpen(true)}>Connect {provider.label}</Button>}>
          {needsConnect ?? `No ${provider.label} token is stored for your account.`} You can also paste a repository URL below once connected.
        </Notice>
      )}
      {showList && (
        <>
          <RepoPicker key={generation} selected={selected} onSelect={onSelect} onUnavailable={handleUnavailable}
            fetchRepos={fetchRepos} providerLabel={provider.label} />
          <p className="text-xs text-muted-foreground">
            Connected{connection?.account_label ? <> as <span className="font-mono text-foreground">{connection.account_label}</span></> : null}.{' '}
            <button type="button" onClick={() => setDialogOpen(true)} className="rounded-sm font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">Replace token</button>
            {' · '}
            <button type="button" onClick={disconnect} className="rounded-sm font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">Disconnect</button>
          </p>
        </>
      )}
      {connect && (
        <ConnectSourceDialog open={dialogOpen} onOpenChange={setDialogOpen} providerId={provider.id} label={provider.label} connect={connect}
          onConnected={() => {
            setNeedsConnect(null);
            setGeneration((g) => g + 1);
          }} />
      )}
    </div>
  );
}
