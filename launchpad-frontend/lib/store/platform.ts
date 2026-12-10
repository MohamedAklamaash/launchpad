'use client';

import { create } from 'zustand';
import { infrastructureApi } from '@/lib/api/infrastructures';

interface PlatformState {
  demoMode: boolean;
  status: 'idle' | 'loading' | 'ready' | 'error';
  load: () => Promise<void>;
}

export const usePlatformStore = create<PlatformState>((set, get) => ({
  demoMode: false,
  status: 'idle',

  load: async () => {
    if (get().status !== 'idle') return;
    set({ status: 'loading' });
    try {
      const capabilities = await infrastructureApi.listCapabilities();
      set({ demoMode: capabilities.demo_mode === true, status: 'ready' });
    } catch {
      set({ demoMode: false, status: 'error' });
    }
  },
}));
