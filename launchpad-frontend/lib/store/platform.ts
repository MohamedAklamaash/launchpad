'use client';

import { create } from 'zustand';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { normalizeCapabilities, type ProviderCapability } from '@/lib/cloud-providers';

interface PlatformState {
  demoMode: boolean;
  providers: ProviderCapability[];
  status: 'idle' | 'loading' | 'ready' | 'error';
  load: () => Promise<void>;
}

export const usePlatformStore = create<PlatformState>((set, get) => ({
  demoMode: false,
  providers: normalizeCapabilities(null),
  status: 'idle',

  load: async () => {
    if (get().status === 'loading' || get().status === 'ready') return;
    set({ status: 'loading' });
    try {
      const capabilities = await infrastructureApi.listCapabilities();
      set({
        demoMode: capabilities.demo_mode === true,
        providers: normalizeCapabilities(capabilities),
        status: 'ready',
      });
    } catch {
      set({ demoMode: false, status: 'error' });
    }
  },
}));
