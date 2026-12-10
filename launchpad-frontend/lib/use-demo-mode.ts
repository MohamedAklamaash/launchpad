'use client';

import { useEffect } from 'react';
import { usePlatformStore } from '@/lib/store/platform';

export function useDemoMode(): boolean {
  const demoMode = usePlatformStore((s) => s.demoMode);
  const load = usePlatformStore((s) => s.load);

  useEffect(() => {
    void load();
  }, [load]);

  return demoMode;
}
