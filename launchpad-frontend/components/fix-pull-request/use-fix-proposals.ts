'use client';

import { useEffect, useState } from 'react';
import { fixesApi } from '@/lib/api/fixes';
import { usePlatformStore } from '@/lib/store/platform';
import type { FixProposalList, FixSource } from '@/types/fix-proposals';

export type FixProposalsState = { state: 'idle' | 'loading' | 'failed' } | { state: 'done'; list: FixProposalList };

/**
 * The fixes available for a source, read once when `enabled`. A failure (the provider is not connected,
 * the feature is off) is not shown: the card simply has no button and the steps above it stay as they are.
 */
export function useFixProposals(source: FixSource, enabled: boolean): FixProposalsState {
  const featureOn = usePlatformStore((s) => s.fixPullRequests);
  const key = JSON.stringify(source);
  const [result, setResult] = useState<{ key: string; value: FixProposalsState }>({ key: '', value: { state: 'idle' } });
  const active = enabled && featureOn;

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    fixesApi
      .list(JSON.parse(key) as FixSource)
      .then((list) => !cancelled && setResult({ key, value: { state: 'done', list } }))
      .catch(() => !cancelled && setResult({ key, value: { state: 'failed' } }));
    return () => {
      cancelled = true;
    };
  }, [active, key]);

  if (!active) return { state: 'idle' };
  return result.key === key ? result.value : { state: 'loading' };
}
