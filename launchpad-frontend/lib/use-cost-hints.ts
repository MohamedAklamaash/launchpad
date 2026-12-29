import { useEffect, useState } from 'react';
import { infrastructureOpsApi } from '@/lib/api/infrastructure-ops';
import { parseCostEstimate, type CostEstimate } from '@/lib/cost';
import type { IdleHint } from '@/types/infrastructure';

export interface InfraCostHints {
  estimate?: CostEstimate;
  idle?: IdleHint;
}

/**
 * What the infrastructure costs and whether it sat idle. Best effort: a failure shows nothing.
 * `refreshKey` refetches when something that changes the estimate (an app going to sleep) changes.
 */
export function useCostHints(id: string, enabled: boolean, refreshKey = ''): InfraCostHints | null {
  const [hints, setHints] = useState<InfraCostHints | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    infrastructureOpsApi.getCostHints(id)
      .then((h) => { if (!cancelled) setHints({ estimate: parseCostEstimate(h.estimate), idle: h.idle }); })
      .catch(() => { });
    return () => { cancelled = true; };
  }, [id, enabled, refreshKey]);

  return hints;
}
