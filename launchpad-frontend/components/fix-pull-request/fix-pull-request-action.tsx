'use client';

import { useState } from 'react';
import dynamic from 'next/dynamic';
import { GitPullRequest } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { createButtonLabel, relevantFixes, requestNoun } from '@/lib/fix-proposals';
import type { FixSource } from '@/types/fix-proposals';
import { useFixProposals } from './use-fix-proposals';

const FixPullRequestDialog = dynamic(() => import('./fix-dialog').then((m) => m.FixPullRequestDialog), { ssr: false });

interface Props {
  source: FixSource;
  /** The failure code the card is showing, when it has one. */
  code?: string | null;
  /** The last deploy failed (a source the build refused counts). */
  failed?: boolean;
  /** The repository was inspected and cannot be deployed as it is (the new-application wizard). */
  refused?: boolean;
  /** False when the viewer may not deploy this application: no button, since they could not use it. */
  allowed?: boolean;
}

/**
 * The secondary button on a failure or a refusal: opens a dialog that shows the exact change before
 * anything is written. Renders nothing when the feature is off, nothing applies, or the viewer cannot use it.
 */
export function FixPullRequestAction({ source, code, failed, refused, allowed = true }: Props) {
  const found = useFixProposals(source, allowed);
  const [openId, setOpenId] = useState<string | null>(null);
  if (found.state !== 'done' || !found.list.supported) return null;
  const { list } = found;
  const fixes = relevantFixes(list.proposals, { code, failed, refused });
  if (fixes.length === 0) return null;
  const noun = requestNoun(list);
  const selected = fixes.find((f) => f.id === openId);

  return (
    <>
      {fixes.map((fix) => (
        <Button key={fix.id} type="button" size="sm" variant="outline" data-fix-id={fix.id} onClick={() => setOpenId(fix.id)}>
          <GitPullRequest className="size-3.5" aria-hidden="true" />
          {createButtonLabel(noun, fix, fixes.length > 1)}
        </Button>
      ))}
      {selected && (
        <FixPullRequestDialog open onOpenChange={(open) => !open && setOpenId(null)} source={source} list={list} proposal={selected} />
      )}
    </>
  );
}
