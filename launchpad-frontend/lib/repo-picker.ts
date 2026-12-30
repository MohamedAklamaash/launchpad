import type { GithubRepository } from '@/lib/api/github';

/** Each source lists at most this many repositories in one go; past it, search is the way to reach the rest. */
export const SOURCE_LIST_CAP = 100;

const RECENT_KEY = 'launchpad.recent-repos';
const RECENT_MAX = 20;

export function readRecentRepos(): string[] {
  try {
    const raw = JSON.parse(window.localStorage.getItem(RECENT_KEY) ?? '[]') as unknown;
    return Array.isArray(raw) ? raw.filter((u): u is string => typeof u === 'string').slice(0, RECENT_MAX) : [];
  } catch {
    return [];
  }
}

export function rememberRecentRepo(url: string): string[] {
  const next = [url, ...readRecentRepos().filter((u) => u !== url)].slice(0, RECENT_MAX);
  try {
    window.localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    // A convenience: without storage the list is just alphabetical.
  }
  return next;
}

function matches(repo: GithubRepository, query: string): boolean {
  const q = query.trim().toLowerCase();
  return !q || repo.full_name.toLowerCase().includes(q) || (repo.description ?? '').toLowerCase().includes(q);
}

/**
 * What the list shows: the first fetch filtered on the client as the person types, plus whatever a
 * source's own search returned for the same query (for sources whose first fetch hit the cap), then
 * the repositories picked before, newest pick first, then the rest by name.
 */
export function visibleRepos(args: {
  repos: GithubRepository[];
  query: string;
  only: string | null;
  recents: string[];
  fromSearch: GithubRepository[];
}): GithubRepository[] {
  const { repos, query, only, recents, fromSearch } = args;
  const seen = new Set<string>();
  const out: GithubRepository[] = [];
  for (const r of [...repos.filter((x) => matches(x, query)), ...fromSearch]) {
    const key = r.html_url || `${r.source}:${r.full_name}`;
    if (seen.has(key) || (only && r.source !== only)) continue;
    seen.add(key);
    out.push(r);
  }
  const rank = (r: GithubRepository) => {
    const i = recents.indexOf(r.html_url);
    return i === -1 ? Number.MAX_SAFE_INTEGER : i;
  };
  return out.sort((a, b) => rank(a) - rank(b) || a.full_name.localeCompare(b.full_name));
}

/** Repositories per source in the first fetch, for the filter chips. */
export function countBySource(repos: GithubRepository[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const r of repos) if (r.source) counts.set(r.source, (counts.get(r.source) ?? 0) + 1);
  return counts;
}

/** Sources whose first fetch filled the cap: their list may be longer than what the client holds. */
export function cappedSources(repos: GithubRepository[]): string[] {
  return [...countBySource(repos)].filter(([, n]) => n >= SOURCE_LIST_CAP).map(([id]) => id);
}

export function relativeTime(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return '';
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return '';
  const days = Math.floor((now - time) / 86_400_000);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months < 12 ? `${months} mo ago` : `${Math.floor(months / 12)} y ago`;
}

/** `owner/repo`: the owner is dimmed in the row, so the picker needs the two halves. */
export function splitFullName(fullName: string): { owner: string; name: string } {
  const i = fullName.lastIndexOf('/');
  return i === -1 ? { owner: '', name: fullName } : { owner: fullName.slice(0, i + 1), name: fullName.slice(i + 1) };
}
