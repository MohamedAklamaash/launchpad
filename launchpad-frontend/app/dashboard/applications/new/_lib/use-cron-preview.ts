import { useEffect, useState } from 'react';
import { applicationApi } from '@/lib/api/applications';
import { loadPreview, type PreviewState } from '@/lib/jobs';

const DEBOUNCE_MS = 400;

export function useCronPreview(active: boolean, schedule: string, timezone: string): PreviewState {
  const [preview, setPreview] = useState<PreviewState>({ state: 'idle' });

  useEffect(() => {
    if (!active) return;
    let live = true;
    const timer = setTimeout(() => {
      setPreview({ state: 'loading' });
      loadPreview(applicationApi.cronPreview, schedule, timezone).then((next) => {
        if (live) setPreview(next);
      });
    }, DEBOUNCE_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [active, schedule, timezone]);

  return active ? preview : { state: 'idle' };
}
