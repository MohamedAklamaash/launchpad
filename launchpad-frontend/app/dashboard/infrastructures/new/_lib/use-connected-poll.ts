import { useEffect, useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';

export type ConnectState = 'waiting' | 'timeout' | 'connected' | 'failed';

export interface ConnectPoll {
  state: ConnectState;
  /** Seconds since this page started waiting. */
  elapsedSec: number;
  /** Set when the infrastructure left PENDING without ever authenticating. */
  failedStatus?: string;
}

const POLL_MS = 5_000;
const TICK_MS = 15_000;
/** After this long with no callback, the page stops saying "any moment now" and offers help. */
export const TIMEOUT_SEC = 5 * 60;

/**
 * Watches a just-created infrastructure for the onboarding callback. Connected means the
 * account authenticated; a non-PENDING status that never authenticated is a failure, not a
 * success. Keeps polling after the timeout, because the script may still be running.
 */
export function useConnectedPoll(createdId: string | undefined): ConnectPoll {
  const [startedAt] = useState(() => Date.now());
  const [now, setNow] = useState(startedAt);
  const [outcome, setOutcome] = useState<{ state: 'connected' | 'failed'; failedStatus?: string } | null>(null);

  useEffect(() => {
    if (!createdId || outcome) return;
    const timer = setInterval(() => {
      infrastructureApi
        .get(createdId)
        .then((i) => {
          if (i.is_cloud_authenticated) setOutcome({ state: 'connected' });
          else if (i.status !== 'PENDING') setOutcome({ state: 'failed', failedStatus: i.status });
        })
        .catch(() => { });
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [createdId, outcome]);

  useEffect(() => {
    if (outcome) return;
    const tick = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(tick);
  }, [outcome]);

  const elapsedSec = Math.max(0, Math.round((now - startedAt) / 1000));
  if (outcome) return { state: outcome.state, elapsedSec, failedStatus: outcome.failedStatus };
  return { state: elapsedSec >= TIMEOUT_SEC ? 'timeout' : 'waiting', elapsedSec };
}

export function elapsedText(sec: number): string {
  if (sec < 60) return 'started under a minute ago';
  const min = Math.round(sec / 60);
  return `${min} min waiting`;
}
