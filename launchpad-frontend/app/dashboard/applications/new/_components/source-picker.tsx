'use client';

import { useState } from 'react';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { SourceMark } from '@/components/source-mark';
import { sourcesApi } from '@/lib/api/sources';
import type { GithubRepository } from '@/lib/api/github';
import { RECONNECT_CODES, repoUrlPlaceholder, shortRepoName, type SourceProviderCap } from '@/lib/source-providers';
import { cn } from '@/lib/utils';
import { RepoPicker } from './repo-picker';

interface Props {
  url: string;
  urlInvalid: boolean;
  sourceProviders: SourceProviderCap[];
  sourceProvider: string;
  onSourceProviderChange: (id: string) => void;
  onPickRepo: (repo: GithubRepository) => void;
  onUrlChange: (url: string) => void;
}

/** Step one and only: the merged repository list, with a pasted URL as the way around it. */
export function SourcePicker({ url, urlInvalid, sourceProviders, sourceProvider, onSourceProviderChange, onPickRepo, onUrlChange }: Props) {
  const [reason, setReason] = useState<string | null>(null);
  const [code, setCode] = useState<string | null>(null);
  const [manual, setManual] = useState(false);
  const showUrl = manual || reason !== null;
  const active = sourceProviders.find((p) => p.id === sourceProvider) ?? sourceProviders[0];

  const changeProvider = (id: string) => {
    setReason(null);
    setCode(null);
    setManual(false);
    onSourceProviderChange(id);
  };

  return (
    <div className="space-y-4">
      {showUrl && sourceProviders.length > 1 && (
        <div role="radiogroup" aria-label="Where the code lives" className="flex flex-wrap gap-2">
          {sourceProviders.map((p) => {
            const checked = p.id === active.id;
            return (
              <button key={p.id} type="button" role="radio" aria-checked={checked} onClick={() => changeProvider(p.id)}
                className={cn(
                  'inline-flex items-center gap-2 rounded-md border border-border px-3 py-1.5 text-sm outline-none transition-colors hover:bg-surface-1 focus-visible:ring-2 focus-visible:ring-ring/60',
                  checked && 'border-brand bg-brand-soft text-foreground',
                )}>
                <SourceMark id={p.id} size={16} />
                {p.label}
              </button>
            );
          })}
        </div>
      )}

      {reason === null ? (
        <RepoPicker selected={url || null} onSelect={onPickRepo} onUnavailable={(r, c) => { setReason(r); setCode(c ?? null); }} />
      ) : (
        <Notice tone="info" title="Your repositories could not be listed"
          action={active.oauth && code && RECONNECT_CODES.has(code) ? (
            <Button type="button" size="sm" onClick={() => void sourcesApi.startOAuth(active.oauth!.path)}>Connect {active.label}</Button>
          ) : undefined}>
          {reason} You can also connect a source under Settings, or paste the repository URL.
        </Notice>
      )}

      {showUrl ? (
        <Field id="app-github-url" label={`${active.label} URL`} hint={repoUrlPlaceholder(active.id)}
          error={urlInvalid ? `Enter a ${active.label} repository URL.` : undefined} fix={urlInvalid ? `It looks like ${repoUrlPlaceholder(active.id)}.` : undefined}>
          <Input id="app-github-url" value={url} onChange={(e) => onUrlChange(e.target.value)}
            placeholder={repoUrlPlaceholder(active.id)} className="font-mono"
            aria-invalid={urlInvalid || undefined} aria-describedby={urlInvalid ? fieldErrorId('app-github-url') : fieldHintId('app-github-url')} />
        </Field>
      ) : (
        <p className="text-xs text-muted-foreground">
          {url ? <>Selected <span className="font-mono text-foreground">{shortRepoName(url)}</span>. </> : null}
          <button type="button" onClick={() => setManual(true)} className="rounded-sm font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
            Paste a URL instead
          </button>
        </p>
      )}
    </div>
  );
}
