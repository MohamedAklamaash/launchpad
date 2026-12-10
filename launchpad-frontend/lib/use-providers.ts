'use client';

import { useEffect } from 'react';
import { usePlatformStore } from '@/lib/store/platform';

export function useProviders() {
  const providers = usePlatformStore((s) => s.providers);
  const status = usePlatformStore((s) => s.status);
  const load = usePlatformStore((s) => s.load);

  useEffect(() => {
    void load();
  }, [load]);

  return { providers, loading: status === 'idle' || status === 'loading' };
}
