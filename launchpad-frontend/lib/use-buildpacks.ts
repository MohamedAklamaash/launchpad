'use client';

import { useEffect } from 'react';
import { usePlatformStore } from '@/lib/store/platform';
import type { BuildpacksCapability } from '@/lib/build-strategy';

export function useBuildpacks(): BuildpacksCapability {
  const buildpacks = usePlatformStore((s) => s.buildpacks);
  const load = usePlatformStore((s) => s.load);

  useEffect(() => {
    void load();
  }, [load]);

  return buildpacks;
}
