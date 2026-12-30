'use client';

import { useEffect, useId, useState } from 'react';
import { Check, GitBranch, Lock, Search } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import { githubApi, type GithubRepository } from '@/lib/api/github';
import type { RepoListing, SourceListingError } from '@/lib/api/sources';
import { filterBySource, sourceChoices } from '@/lib/repo-listing';

export type PickerState = 'loading' | 'ready' | 'unavailable';

interface Props {
  selected: string | null;
  onSelect: (repo: GithubRepository) => void;
  /** Called once with the reason when the list cannot be loaded (no token, provider down). */
  onUnavailable: (reason: string, code?: string) => void;
  /** Defaults to the GitHub list; other providers pass their own. */
  fetchRepos?: (q: string) => Promise<GithubRepository[] | RepoListing>;
  providerLabel?: string;
}

const DEBOUNCE_MS = 250;

function relative(iso: string | null): string {
  if (!iso) return '';
  const days = Math.round((Date.now() - Date.parse(iso)) / 86_400_000);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 30) return `${days} days ago`;
  const months = Math.round(days / 30);
  return months < 12 ? `${months} mo ago` : `${Math.round(months / 12)} y ago`;
}

/** Search over the repositories the signed-in GitHub account can push to; one click picks one. */
export function RepoPicker({ selected, onSelect, onUnavailable, fetchRepos = githubApi.listRepositories, providerLabel = 'GitHub' }: Props) {
  const [query, setQuery] = useState('');
  const [repos, setRepos] = useState<GithubRepository[] | null>(null);
  const [errors, setErrors] = useState<SourceListingError[]>([]);
  const [only, setOnly] = useState<string | null>(null);
  const [state, setState] = useState<PickerState>('loading');
  const listId = useId();

  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      fetchRepos(query)
        .then((result) => {
          if (!live) return;
          const listing = Array.isArray(result) ? { repositories: result, errors: [] } : result;
          setRepos(listing.repositories);
          setErrors(listing.errors);
          setState('ready');
        })
        .catch((err: unknown) => {
          if (!live) return;
          const error = err as { response?: { data?: { error?: string; code?: string } } };
          setState('unavailable');
          onUnavailable(error.response?.data?.error || `Could not list your ${providerLabel} repositories.`, error.response?.data?.code);
        });
    }, repos === null ? 0 : DEBOUNCE_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `repos === null` only decides the first fetch's delay; onUnavailable is a state setter
  }, [query, fetchRepos]);

  if (state === 'unavailable') return null;
  const choices = sourceChoices(repos ?? [], errors);
  const shown = filterBySource(repos ?? [], only);

  return (
    <div className="space-y-2">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input
          aria-label="Search your repositories"
          role="combobox"
          aria-expanded="true"
          aria-controls={listId}
          autoComplete="off"
          placeholder="Search your repositories"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="pl-8"
        />
      </div>
      {choices.length > 1 && (
        <div role="group" aria-label="Source" className="flex flex-wrap gap-1.5">
          {[{ id: null, label: 'All' }, ...choices].map((c) => (
            <button key={c.id ?? 'all'} type="button" aria-pressed={only === c.id} onClick={() => setOnly(c.id)}
              className={cn('rounded-md border border-border px-2 py-1 text-xs outline-none hover:bg-surface-1 focus-visible:ring-2 focus-visible:ring-ring/60', only === c.id && 'border-brand bg-brand-soft')}>
              {c.label}
            </button>
          ))}
        </div>
      )}
      {errors.length > 0 && (
        <ul aria-label="Sources that could not be listed" className="space-y-1">
          {errors.map((e) => (
            <li key={`${e.source}:${e.base_url ?? ''}`} className="rounded-md border border-warning/40 bg-warning-soft px-3 py-2 text-xs text-foreground">
              <span className="font-medium">{e.source_label}:</span> {e.error}
            </li>
          ))}
        </ul>
      )}
      {state === 'loading' || repos === null ? (
        <div className="space-y-2 rounded-md border border-border p-3" role="status" aria-busy="true" aria-label="Loading repositories">
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-3/5" />
        </div>
      ) : shown.length === 0 ? (
        <p className="rounded-md border border-dashed border-border px-3 py-4 text-center text-xs text-muted-foreground">
          {query ? `No repository matches “${query}”.` : `No repositories found on this ${providerLabel} account.`} You can paste a URL below instead.
        </p>
      ) : (
        <ul id={listId} role="listbox" aria-label="Your repositories" className="max-h-64 divide-y divide-border overflow-y-auto rounded-md border border-border bg-card">
          {shown.map((r) => {
            const isSelected = selected === r.html_url;
            return (
              <li key={r.html_url || `${r.source}:${r.full_name}`} role="presentation">
                <button
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => onSelect(r)}
                  className={cn(
                    'flex w-full items-center gap-3 px-3 py-2 text-left outline-none transition-colors hover:bg-surface-1 focus-visible:bg-surface-1 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60',
                    isSelected && 'bg-brand-soft',
                  )}
                >
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="truncate font-mono text-sm text-foreground">{r.full_name}</span>
                      {r.source_label && choices.length > 1 && (
                        <span className="shrink-0 rounded border border-border px-1 text-[10px] uppercase tracking-wide text-muted-foreground">{r.source_label}</span>
                      )}
                      {r.private && <Lock className="size-3 shrink-0 text-muted-foreground" aria-label="private" />}
                    </span>
                    {r.description && <span className="block truncate text-xs text-muted-foreground">{r.description}</span>}
                  </span>
                  <span className="hidden shrink-0 items-center gap-1 font-mono text-xs text-muted-foreground sm:inline-flex">
                    <GitBranch className="size-3" aria-hidden="true" />
                    {r.default_branch}
                  </span>
                  <span className="shrink-0 text-xs text-muted-foreground tabular">{relative(r.pushed_at)}</span>
                  {isSelected && <Check className="size-4 shrink-0 text-brand" aria-hidden="true" />}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {repos && repos.length >= 100 && (
        <p className="text-xs text-muted-foreground">Showing the 100 most recently pushed. Type to narrow the list.</p>
      )}
    </div>
  );
}
