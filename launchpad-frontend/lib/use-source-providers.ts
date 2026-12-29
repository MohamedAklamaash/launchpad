'use client';

import { useEffect } from 'react';
import { usePlatformStore } from '@/lib/store/platform';

export function useSourceProviders() {
  const sourceProviders = usePlatformStore((s) => s.sourceProviders);
  const load = usePlatformStore((s) => s.load);

  useEffect(() => {
    void load();
  }, [load]);

  return sourceProviders;
}
