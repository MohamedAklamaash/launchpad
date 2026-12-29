'use client';

import { useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { describeApiError } from '@/lib/api-error';
import { sourcesApi, type SourceConnection } from '@/lib/api/sources';
import { connectDraftError, connectPayload, type SourceConnect } from '@/lib/source-providers';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  providerId: string;
  label: string;
  connect: SourceConnect;
  onConnected: (connection: SourceConnection) => void;
}

export function ConnectSourceDialog({ open, onOpenChange, providerId, label, connect, onConnected }: Props) {
  const [token, setToken] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [username, setUsername] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const draft = { token, baseUrl, username };
    const invalid = connectDraftError(connect, draft);
    if (invalid) {
      setError(invalid);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const connection = await sourcesApi.connect(providerId, connectPayload(connect, draft));
      setToken('');
      onConnected(connection);
      onOpenChange(false);
    } catch (err: unknown) {
      setError(describeApiError(err, `${label} did not accept that token.`).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle className="text-base font-semibold">Connect {label}</DialogTitle>
            <DialogDescription>
              Launchpad has no {label} login of its own, so it reads your repositories with a token you create. It is stored encrypted and never shown again.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2 text-sm text-muted-foreground">
            <p>Create the token with these permissions:</p>
            <ul className="list-disc space-y-0.5 pl-5">
              {connect.scopes.map((s) => (
                <li key={s}><span className="font-mono text-foreground">{s}</span></li>
              ))}
            </ul>
            {connect.help && <p className="text-xs">{connect.help}</p>}
            <a href={connect.token_url} target="_blank" rel="noopener noreferrer"
              className="inline-flex items-center gap-1 rounded-sm text-xs font-medium text-foreground underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
              Where to create the token <ExternalLink className="size-3" aria-hidden="true" />
            </a>
          </div>
          {connect.supports_base_url && (
            <Field id="source-base-url" label="Server address" optional hint={connect.default_base_url ? `Blank uses ${connect.default_base_url}` : 'https://git.example.com'}>
              <Input id="source-base-url" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} autoComplete="off"
                placeholder={connect.default_base_url ?? 'https://git.example.com'} className="font-mono" aria-describedby={fieldHintId('source-base-url')} />
            </Field>
          )}
          {connect.username_label && (
            <Field id="source-username" label={connect.username_label}>
              <Input id="source-username" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" className="font-mono" />
            </Field>
          )}
          <Field id="source-token" label={connect.token_label} error={error ?? undefined}>
            <Input id="source-token" type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" spellCheck={false}
              className="font-mono" aria-invalid={error ? true : undefined} aria-describedby={error ? fieldErrorId('source-token') : undefined} />
          </Field>
          <Notice tone="info">You can revoke the token at any time from {label}, or disconnect it here.</Notice>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={saving}>{saving ? 'Checking token…' : `Connect ${label}`}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
