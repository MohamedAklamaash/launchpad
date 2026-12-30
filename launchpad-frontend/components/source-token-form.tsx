'use client';

import { useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { SourceTokenHowTo } from '@/components/source-token-howto';
import { describeApiError } from '@/lib/api-error';
import { connectFailure } from '@/lib/source-howto';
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
      const info = describeApiError(err, `${label} did not accept that token.`);
      const code = (err as { response?: { data?: { code?: string } } }).response?.data?.code;
      setError(info.status === 400 ? connectFailure(providerId, label, connect, code, info.message) : info.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4" noValidate aria-label={`Connect ${label} with an access token`}>
      {connect.supports_base_url && (
        <Field id={ids.base} label="Self-managed server address" optional error={baseUrlError ?? undefined}
          hint={`Blank uses ${connect.default_base_url ?? 'the public site'}`}>
          <Input id={ids.base} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} autoComplete="off" inputMode="url"
            placeholder="https://git.example.com" className="font-mono" aria-invalid={baseUrlError ? true : undefined}
            aria-describedby={baseUrlError ? fieldErrorId(ids.base) : fieldHintId(ids.base)} />
        </Field>
      )}
      <SourceTokenHowTo id={providerId} label={label} connect={connect} baseUrl={baseUrl} />
      {connect.username_label && (
        <Field id={ids.user} label={connect.username_label}>
          <Input id={ids.user} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" className="font-mono" />
        </Field>
      )}
      <Field id={ids.token} label={connect.token_label} error={error ?? undefined}>
        <Input id={ids.token} type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" spellCheck={false}
          className="font-mono" aria-invalid={error ? true : undefined} aria-describedby={error ? fieldErrorId(ids.token) : undefined} />
      </Field>
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={saving}>{saving ? 'Checking token…' : `Connect ${label}`}</Button>
      </div>
    </form>
  );
}
