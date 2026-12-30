'use client';

import { Check, GitBranch, Lock } from 'lucide-react';
import { SourceMark } from '@/components/source-mark';
import type { GithubRepository } from '@/lib/api/github';
import { relativeTime, splitFullName } from '@/lib/repo-picker';
import { cn } from '@/lib/utils';

export const ROW_HEIGHT = 'min-h-12';

export function RepoRow({
  repo,
  id,
  selected,
  active,
  onPick,
}: {
  repo: GithubRepository;
  id: string;
  selected: boolean;
  active: boolean;
  onPick: () => void;
}) {
  const { owner, name } = splitFullName(repo.full_name);
  const updated = relativeTime(repo.pushed_at);
  return (
    <li
      id={id}
      role="option"
      aria-selected={selected}
      data-active={active || undefined}
      onMouseDown={(e) => e.preventDefault()}
      onClick={onPick}
      className={cn(
        'flex cursor-pointer items-center gap-3 px-3 py-2 transition-colors hover:bg-surface-1',
        ROW_HEIGHT,
        active && 'bg-surface-1 ring-2 ring-inset ring-ring/60',
        selected && 'bg-brand-soft',
      )}
    >
      <SourceMark id={repo.source ?? ''} size={16} />
      <span className="sr-only">{repo.source_label}</span>
      <span className="flex min-w-0 flex-1 items-center gap-1.5">
        <span className="truncate font-mono text-sm">
          <span className="text-muted-foreground">{owner}</span>
          <span className="font-medium text-foreground">{name}</span>
        </span>
        {repo.private && <Lock className="size-3 shrink-0 text-muted-foreground" role="img" aria-label="Private" />}
      </span>
      <span className="hidden shrink-0 items-center gap-1 font-mono text-xs text-muted-foreground sm:inline-flex">
        <GitBranch className="size-3" aria-hidden="true" />
        <span className="sr-only">Default branch </span>
        {repo.default_branch}
      </span>
      {updated && (
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
          <span className="sr-only">Updated </span>
          {updated}
        </span>
      )}
      {selected && <Check className="size-4 shrink-0 text-brand" aria-hidden="true" />}
    </li>
  );
}
