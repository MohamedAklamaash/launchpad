'use client';

import { useId, useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { describeApiError } from '@/lib/api-error';
import { sourcesApi, type SourceConnection } from '@/lib/api/sources';
import { connectDraftError, connectPayload, type SourceConnect } from '@/lib/source-providers';

interface Props {
  providerId: string;
  label: string;
  connect: SourceConnect;
  onConnected: (connection: SourceConnection) => void;
  onCancel: () => void;
}

/** Paste an access token for one source: scopes to grant, a self-managed address when the source has one, a live check. */
export function SourceTokenForm({ providerId, label, connect, onConnected, onCancel }: Props) {
  const [token, setToken] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [username, setUsername] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [baseUrlError, setBaseUrlError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const uid = useId();
  const ids = { base: `${uid}-base`, user: `${uid}-user`, token: `${uid}-token` };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const draft = { token, baseUrl, username };
    const invalid = connectDraftError(connect, draft);
    if (invalid) {
      if (connect.supports_base_url && baseUrl.trim() && /https/.test(invalid)) setBaseUrlError(invalid);
      else setError(invalid);
      return;
    }
    setSaving(true);
    setError(null);
    setBaseUrlError(null);
    try {
      const connection = await sourcesApi.connect(providerId, connectPayload(connect, draft));
      setToken('');
      onConnected(connection);
    } catch (err: unknown) {
      setError(describeApiError(err, `${label} did not accept that token.`).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4" noValidate aria-label={`Connect ${label} with an access token`}>
      <div className="space-y-2 text-sm text-muted-foreground">
        <p>
          Create a token with {connect.scopes.length === 1 ? 'this permission' : 'these permissions'}:{' '}
          {connect.scopes.map((s, i) => (
            <span key={s}>
              {i > 0 && ', '}
              <span className="font-mono text-foreground">{s}</span>
            </span>
          ))}
        </p>
        {connect.help && <p className="text-xs">{connect.help}</p>}
        {connect.supports_base_url && <p className="text-xs">Running your own server? Enter its https address below.</p>}
        <a href={connect.token_url} target="_blank" rel="noopener noreferrer"
          className="inline-flex items-center gap-1 rounded-sm text-xs font-medium text-foreground underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
          Where to create the token <ExternalLink className="size-3" aria-hidden="true" />
        </a>
      </div>
      {connect.supports_base_url && (
        <Field id={ids.base} label="Self-managed server address" optional error={baseUrlError ?? undefined}
          hint={`Blank uses ${connect.default_base_url ?? 'the public site'}`}>
          <Input id={ids.base} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} autoComplete="off" inputMode="url"
            placeholder="https://git.example.com" className="font-mono" aria-invalid={baseUrlError ? true : undefined}
            aria-describedby={baseUrlError ? fieldErrorId(ids.base) : fieldHintId(ids.base)} />
        </Field>
      )}
      {connect.username_label && (
        <Field id={ids.user} label={connect.username_label}>
          <Input id={ids.user} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" className="font-mono" />
        </Field>
      )}
      <Field id={ids.token} label={connect.token_label} error={error ?? undefined}>
        <Input id={ids.token} type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" spellCheck={false}
          className="font-mono" aria-invalid={error ? true : undefined} aria-describedby={error ? fieldErrorId(ids.token) : `${ids.token}-note`} />
      </Field>
      <p id={`${ids.token}-note`} className="text-xs text-muted-foreground">
        Stored encrypted and never shown again. You can revoke it at {label} at any time.
      </p>
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={saving}>{saving ? 'Checking token…' : `Connect ${label}`}</Button>
      </div>
    </form>
  );
}
