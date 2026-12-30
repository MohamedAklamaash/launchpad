import type { GithubRepository } from '@/lib/api/github';
import type { SourceListingError } from '@/lib/api/sources';

export interface SourceChoice {
  id: string;
  label: string;
}

export function sourceChoices(repos: GithubRepository[], errors: SourceListingError[]): SourceChoice[] {
  const seen = new Map<string, string>();
  for (const r of repos) if (r.source) seen.set(r.source, r.source_label || r.source);
  for (const e of errors) seen.set(e.source, e.source_label || e.source);
  return [...seen].map(([id, label]) => ({ id, label }));
}

export function filterBySource(repos: GithubRepository[], only: string | null): GithubRepository[] {
  return only ? repos.filter((r) => r.source === only) : repos;
}
