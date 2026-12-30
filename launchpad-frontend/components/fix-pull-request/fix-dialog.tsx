'use client';

import { useState } from 'react';
import { ExternalLink, GitPullRequest } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ConnectSourceButton } from '@/components/connect-source-button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ErrorState, Notice } from '@/components/ui/notice';
import { fixesApi } from '@/lib/api/fixes';
import { attribution, blockedTitle, describeFixError, reconnectLabel, redeployText, requestNoun } from '@/lib/fix-proposals';
import { fixCard } from '@/lib/failure-fix';
import { usePlatformStore } from '@/lib/store/platform';
import type { FixError, FixProposal, FixProposalList, FixPullRequestResult, FixSource } from '@/types/fix-proposals';
import { FileDiff } from './diff-view';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  source: FixSource;
  list: FixProposalList;
  proposal: FixProposal;
}

type Phase = { name: 'review' } | { name: 'creating' } | { name: 'done'; result: FixPullRequestResult } | { name: 'failed'; error: FixError };

function Facts({ list, proposal }: { list: FixProposalList; proposal: FixProposal }) {
  const rows: [string, string][] = [
    ['Repository', list.repository ?? ''],
    ['Opens against', list.branch ?? ''],
    ['New branch', `launchpad/fix-${proposal.id}`],
    ['Committed as', attribution(list)],
  ];
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-md border border-border bg-surface-1 px-3 py-2 text-xs">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="min-w-0 break-words font-medium text-foreground">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Reconnect({ list, access }: { list: FixProposalList; access: NonNullable<FixProposalList['access']> }) {
  const provider = usePlatformStore((s) => s.sourceProviders).find((p) => p.id === list.provider);
  const label = reconnectLabel(access);
  if (!provider || !label) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 pt-1">
      <ConnectSourceButton provider={provider} reconnect variant="outline" label={label} />
    </div>
  );
}

function Blocked({ list }: { list: FixProposalList }) {
  const access = list.access!;
  return (
    <Notice tone="warning" title={blockedTitle(access)}>
      <p>{access.message}</p>
      <Reconnect list={list} access={access} />
      <p className="pt-1">Or make the change yourself: the steps in the fix card do the same by hand.</p>
    </Notice>
  );
}

function Done({ result, list }: { result: FixPullRequestResult; list: FixProposalList }) {
  const noun = requestNoun(result);
  return (
    <div className="space-y-3" data-testid="fix-pr-success">
      <Notice tone="success" title={result.pull_request.created ? `${capitalise(noun)} opened` : `A ${noun} for this fix is already open`}>
        {redeployText(list.redeploy, noun)}
      </Notice>
      <a
        href={result.pull_request.url}
        target="_blank"
        rel="noreferrer"
        className="inline-flex items-center gap-1.5 break-all text-sm font-medium text-brand underline-offset-4 hover:underline"
      >
        View the {noun} on {result.label}
        <ExternalLink className="size-3.5 shrink-0" aria-hidden="true" />
      </a>
    </div>
  );
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function Failed({ error, list }: { error: FixError; list: FixProposalList }) {
  return (
    <ErrorState
      title={`Launchpad could not open the ${requestNoun(list)}`}
      reason={error.hint?.reason ?? error.message}
      fix={error.hint ? fixCard(error.hint, 'Pull request failed') : undefined}
      code={error.code}
      details={error.hint ? error.message : undefined}
      action={error.access ? <Reconnect list={list} access={error.access} /> : undefined}
    />
  );
}

export function FixPullRequestDialog({ open, onOpenChange, source, list, proposal }: Props) {
  const [phase, setPhase] = useState<Phase>({ name: 'review' });
  const noun = requestNoun(list);
  const blocked = !!list.access && !list.access.can_write;
  const finished = phase.name === 'done';

  const create = async () => {
    setPhase({ name: 'creating' });
    try {
      setPhase({ name: 'done', result: await fixesApi.createPullRequest(source, proposal.id) });
    } catch (err: unknown) {
      setPhase({ name: 'failed', error: describeFixError(err) });
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-2xl" data-testid="fix-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <GitPullRequest className="size-4 text-muted-foreground" aria-hidden="true" />
            {proposal.title}
          </DialogTitle>
          <DialogDescription>{proposal.explanation}</DialogDescription>
        </DialogHeader>

        {finished ? (
          <Done result={phase.result} list={list} />
        ) : (
          <>
            <Facts list={list} proposal={proposal} />
            {blocked && <Blocked list={list} />}
            {phase.name === 'failed' && <Failed error={phase.error} list={list} />}
            <div className="space-y-3" aria-label="Files this change adds or edits" role="group">
              <p className="text-xs text-muted-foreground">Exactly what Launchpad will commit. Nothing else in the repository is touched, and it never writes to {list.branch ?? 'your branch'} directly.</p>
              {proposal.files.map((file) => (
                <FileDiff key={file.path} file={file} />
              ))}
            </div>
          </>
        )}

        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            {finished ? 'Close' : 'Cancel'}
          </Button>
          {!finished && (
            <Button type="button" onClick={create} disabled={blocked || phase.name === 'creating'}>
              {phase.name === 'creating' ? `Creating ${noun}…` : `Create ${noun}`}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
