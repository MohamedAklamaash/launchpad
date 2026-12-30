'use client';

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import dynamic from 'next/dynamic';
import { Search } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { SourceMark } from '@/components/source-mark';
import { describeApiError } from '@/lib/api-error';
import type { GithubRepository } from '@/lib/api/github';
import { sourcesApi, type SourceListingError } from '@/lib/api/sources';
import { cappedSources, countBySource, readRecentRepos, rememberRecentRepo, SOURCE_LIST_CAP, visibleRepos } from '@/lib/repo-picker';
import { clearNeedsReconnect, markNeedsReconnect } from '@/lib/source-connections';
import { RECONNECT_CODES, sourceLabel } from '@/lib/source-providers';
import { useSourceProviders } from '@/lib/use-source-providers';
import { cn } from '@/lib/utils';
import { ROW_HEIGHT, RepoRow } from './repo-picker-parts';

const NoSourcesState = dynamic(() => import('./repo-picker-states').then((m) => m.NoSourcesState), { ssr: false });
const SourceErrorRow = dynamic(() => import('./repo-picker-states').then((m) => m.SourceErrorRow), { ssr: false });

interface Props {
  selected: string | null;
  onSelect: (repo: GithubRepository) => void;
  /** Called with the reason when the list cannot be loaded at all (not for one failing source). */
  onUnavailable: (reason: string, code?: string) => void;
}

const DEBOUNCE_MS = 300;

const tag = (repos: GithubRepository[], id: string, label: string): GithubRepository[] =>
  repos.map((r) => ({ ...r, source: r.source ?? id, source_label: r.source_label ?? label }));

type SearchState = 'searching' | 'failed';

/**
 * One combobox over every connected source: the first fetch is searched on the client as you type;
 * a source that filled the 100-repository cap is also searched on its own side, so the rest of a
 * large account stays reachable. A source that fails is one row with its own next click.
 */
export function RepoPicker({ selected, onSelect, onUnavailable }: Props) {
  const providers = useSourceProviders();
  const [repos, setRepos] = useState<GithubRepository[] | null>(null);
  const [errors, setErrors] = useState<SourceListingError[]>([]);
  const [noSources, setNoSources] = useState(false);
  const [query, setQuery] = useState('');
  const [only, setOnly] = useState<string | null>(null);
  const [active, setActive] = useState(-1);
  const [recents, setRecents] = useState<string[]>([]);
  const [retrying, setRetrying] = useState<Set<string>>(new Set());
  const [searchState, setSearchState] = useState<Record<string, SearchState>>({});
  const [searched, setSearched] = useState<{ query: string; repos: GithubRepository[] }>({ query: '', repos: [] });
  const unavailable = useRef(onUnavailable);
  useEffect(() => {
    unavailable.current = onUnavailable;
  });
  const listId = useId();
  const listRef = useRef<HTMLUListElement>(null);

  const load = useCallback(() => {
    setRepos(null);
    setNoSources(false);
    sourcesApi
      .listAllRepositories('')
      .then((listing) => {
        setRepos(listing.repositories);
        setErrors(listing.errors);
      })
      .catch((err: unknown) => {
        const data = (err as { response?: { data?: { error?: string; code?: string } } }).response?.data;
        if (data?.code === 'source_not_connected') {
          setNoSources(true);
          setRepos([]);
          return;
        }
        setRepos([]);
        unavailable.current(describeApiError(err, 'Could not list your repositories.').message, data?.code);
      });
  }, []);

  useEffect(() => {
    setRecents(readRecentRepos());
    load();
  }, [load]);

  useEffect(() => {
    for (const e of errors) if (RECONNECT_CODES.has(e.code)) markNeedsReconnect(e.source);
    for (const id of countBySource(repos ?? []).keys()) clearNeedsReconnect(id);
  }, [errors, repos]);

  const capped = useMemo(() => cappedSources(repos ?? []), [repos]);
  const term = query.trim();

  useEffect(() => {
    const targets = capped.filter((id) => !only || id === only);
    if (!term || targets.length === 0) {
      setSearchState({});
      setSearched({ query: '', repos: [] });
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      setSearchState(Object.fromEntries(targets.map((id) => [id, 'searching' as const])));
      Promise.all(
        targets.map((id) =>
          sourcesApi
            .listRepositories(id, term)
            .then((found) => ({ id, found: tag(found, id, sourceLabel(providers, id)) }))
            .catch(() => ({ id, found: null })),
        ),
      ).then((results) => {
        if (!live) return;
        setSearched({ query: term, repos: results.flatMap((r) => r.found ?? []) });
        setSearchState(Object.fromEntries(results.filter((r) => r.found === null).map((r) => [r.id, 'failed' as const])));
      });
    }, DEBOUNCE_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [term, only, capped, providers]);

  const retry = async (source: string) => {
    setRetrying((s) => new Set(s).add(source));
    try {
      const found = tag(await sourcesApi.listRepositories(source, ''), source, sourceLabel(providers, source));
      setRepos((list) => [...(list ?? []).filter((r) => r.source !== source), ...found]);
      setErrors((list) => list.filter((e) => e.source !== source));
    } catch (err: unknown) {
      const message = describeApiError(err, `Could not list your ${sourceLabel(providers, source)} repositories.`).message;
      setErrors((list) => list.map((e) => (e.source === source ? { ...e, error: message } : e)));
    } finally {
      setRetrying((s) => {
        const next = new Set(s);
        next.delete(source);
        return next;
      });
    }
  };

  const shown = useMemo(
    () => visibleRepos({ repos: repos ?? [], query, only, recents, fromSearch: searched.query === term ? searched.repos : [] }),
    [repos, query, only, recents, searched, term],
  );
  const counts = countBySource(repos ?? []);
  const sourceIds = [...new Set([...counts.keys(), ...errors.map((e) => e.source)])];

  useEffect(() => setActive(-1), [query, only]);
  useEffect(() => {
    if (active >= 0) listRef.current?.children[active]?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const pick = (repo: GithubRepository) => {
    setRecents(rememberRecentRepo(repo.html_url));
    onSelect(repo);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown' && shown.length > 0) {
      e.preventDefault();
      setActive((i) => (i + 1) % shown.length);
    } else if (e.key === 'ArrowUp' && shown.length > 0) {
      e.preventDefault();
      setActive((i) => (i <= 0 ? shown.length - 1 : i - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (shown[active]) pick(shown[active]);
    } else if (e.key === 'Escape' && query) {
      e.preventDefault();
      setQuery('');
    }
  };

  if (noSources) return <NoSourcesState providers={providers} onConnected={load} />;

  const searchingIds = Object.entries(searchState).filter(([, s]) => s === 'searching').map(([id]) => id);
  const failedSearchIds = Object.entries(searchState).filter(([, s]) => s === 'failed').map(([id]) => id);
  const cappedShown = capped.filter((id) => !only || id === only);
  const optionId = (i: number) => `${listId}-opt-${i}`;
  const listOpen = repos !== null && shown.length > 0;

  return (
    <div className="space-y-2">
      <div className="relative">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input
          aria-label="Search your repositories"
          role="combobox"
          aria-expanded={listOpen}
          aria-controls={listOpen ? listId : undefined}
          aria-autocomplete="list"
          aria-activedescendant={active >= 0 ? optionId(active) : undefined}
          autoComplete="off"
          spellCheck={false}
          placeholder="Search your repositories"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
          className="h-10 pl-8 text-base sm:h-9 sm:text-sm"
        />
      </div>

      {sourceIds.length > 1 && (
        <div role="group" aria-label="Source" className="flex flex-wrap gap-1.5">
          {[null, ...sourceIds].map((id) => {
            const total = id === null ? (repos ?? []).length : (counts.get(id) ?? 0);
            const more = id === null ? capped.length > 0 : capped.includes(id);
            return (
              <button key={id ?? 'all'} type="button" aria-pressed={only === id} onClick={() => setOnly(id)}
                className={cn('inline-flex items-center gap-1.5 rounded-md border border-border px-2 py-1 text-xs outline-none hover:bg-surface-1 focus-visible:ring-2 focus-visible:ring-ring/60',
                  only === id && 'border-brand bg-brand-soft')}>
                {id !== null && <SourceMark id={id} size={14} />}
                {id === null ? 'All' : sourceLabel(providers, id)}
                <span className="font-mono tabular-nums text-muted-foreground">{total}{more ? '+' : ''}</span>
              </button>
            );
          })}
        </div>
      )}

      {errors.length > 0 && (
        <ul aria-label="Sources that could not be listed" className="space-y-1.5">
          {errors.map((e) => (
            <SourceErrorRow key={`${e.source}:${e.base_url ?? ''}`} error={e} provider={providers.find((p) => p.id === e.source)}
              retrying={retrying.has(e.source)} onRetry={() => void retry(e.source)} />
          ))}
        </ul>
      )}

      {searchingIds.map((id) => (
        <p key={id} role="status" className="text-xs text-muted-foreground">Searching {sourceLabel(providers, id)}…</p>
      ))}
      {failedSearchIds.map((id) => (
        <p key={id} role="status" className="text-xs text-warning">
          Could not search {sourceLabel(providers, id)}. The list shows only what was loaded first.
        </p>
      ))}

      {repos === null ? (
        <div className="divide-y divide-border rounded-md border border-border" role="status" aria-busy="true" aria-label="Loading repositories">
          {[0, 1, 2].map((i) => (
            <div key={i} className={cn('flex items-center gap-3 px-3 py-2', ROW_HEIGHT)}>
              <Skeleton className="size-4 rounded-sm" />
              <Skeleton className="h-4 w-1/2" />
            </div>
          ))}
        </div>
      ) : shown.length === 0 ? (
        <p className="rounded-md border border-dashed border-border px-3 py-4 text-center text-xs text-muted-foreground">
          {term
            ? `No repository matches “${term}”${searchingIds.length > 0 ? ' yet' : ''}.`
            : errors.length > 0 && repos.length === 0
              ? 'Nothing to list until the sources above work again.'
              : 'No repositories found on your connected accounts.'}{' '}
          You can paste a URL below instead.
        </p>
      ) : (
        <ul id={listId} ref={listRef} role="listbox" aria-label="Your repositories"
          className="max-h-72 divide-y divide-border overflow-y-auto rounded-md border border-border bg-card">
          {shown.map((r, i) => (
            <RepoRow key={r.html_url || `${r.source}:${r.full_name}`} repo={r} id={optionId(i)} selected={selected === r.html_url}
              active={i === active} onPick={() => pick(r)} />
          ))}
        </ul>
      )}

      <p className="sr-only" role="status" aria-live="polite">
        {repos === null ? '' : `${shown.length} ${shown.length === 1 ? 'repository' : 'repositories'}`}
      </p>
      {!term && cappedShown.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Showing the {SOURCE_LIST_CAP} most recently pushed on {cappedShown.map((id) => sourceLabel(providers, id)).join(' and ')}. Type to search the rest.
        </p>
      )}
    </div>
  );
}
