'use client';

import { useState } from 'react';
import dynamic from 'next/dynamic';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { SourceMark } from '@/components/source-mark';
import { describeApiError } from '@/lib/api-error';
import { sourcesApi } from '@/lib/api/sources';
import { clearNeedsReconnect } from '@/lib/source-connections';
import { connectKind, type SourceProviderCap } from '@/lib/source-providers';

const ConnectSourceDialog = dynamic(() => import('@/components/connect-source-dialog').then((m) => m.ConnectSourceDialog), { ssr: false });

/**
 * Connect (or reconnect) one source the way its catalog entry says: an OAuth round trip, or the token
 * dialog. Renders nothing for a provider that offers neither. `onConnected` runs after a pasted token
 * is accepted; an OAuth connect leaves the page and comes back with the result in the URL.
 */
export function ConnectSourceButton({
  provider,
  reconnect = false,
  variant = 'default',
  size = 'sm',
  showMark = false,
  label,
  onConnected,
}: {
  provider: SourceProviderCap;
  reconnect?: boolean;
  variant?: 'default' | 'outline';
  size?: 'sm' | 'default';
  showMark?: boolean;
  /** Replaces the default "Connect GitHub" / "Reconnect GitHub" text. */
  label?: string;
  onConnected?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const kind = connectKind(provider);
  if (kind === 'none') return null;

  const start = async () => {
    if (kind === 'token') return setOpen(true);
    if (!provider.oauth) return;
    setBusy(true);
    try {
      await sourcesApi.startOAuth(provider.oauth.path);
    } catch (err: unknown) {
      setBusy(false);
      toast.error(describeApiError(err, `Could not start connecting ${provider.label}.`).message);
    }
  };

  return (
    <>
      <Button type="button" variant={variant} size={size} disabled={busy} onClick={start}>
        {showMark && <SourceMark id={provider.id} size={16} />}
        {busy ? `Opening ${provider.label}…` : (label ?? `${reconnect ? 'Reconnect' : 'Connect'} ${provider.label}`)}
      </Button>
      {provider.connect && open && (
        <ConnectSourceDialog
          open={open}
          onOpenChange={setOpen}
          providerId={provider.id}
          label={provider.label}
          connect={provider.connect}
          onConnected={() => {
            clearNeedsReconnect(provider.id);
            onConnected?.();
          }}
        />
      )}
    </>
  );
}
