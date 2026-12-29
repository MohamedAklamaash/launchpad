'use client';

import { create } from 'zustand';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { normalizeCapabilities, type ProviderCapability } from '@/lib/cloud-providers';

interface PlatformState {
  demoMode: boolean;
  previewDeployments: boolean;
  providers: ProviderCapability[];
  status: 'idle' | 'loading' | 'ready' | 'error';
  load: () => Promise<void>;
}

export const usePlatformStore = create<PlatformState>((set, get) => ({
  demoMode: false,
  previewDeployments: false,
  providers: normalizeCapabilities(null),
  status: 'idle',

  load: async () => {
    if (get().status === 'loading' || get().status === 'ready') return;
    set({ status: 'loading' });
    try {
      const capabilities = await infrastructureApi.listCapabilities();
      set({
        demoMode: capabilities.demo_mode === true,
        previewDeployments: capabilities.preview_deployments === true,
        providers: normalizeCapabilities(capabilities),
        status: 'ready',
      });
    } catch {
      set({ demoMode: false, previewDeployments: false, status: 'error' });
    }
  },
}));
