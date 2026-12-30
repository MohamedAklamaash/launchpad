'use client';

import { create } from 'zustand';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { normalizeCapabilities, type ProviderCapability } from '@/lib/cloud-providers';
import { normalizeSourceProviders, type SourceProviderCap } from '@/lib/source-providers';
import { NO_BUILDPACKS, normalizeBuildpacks, type BuildpacksCapability } from '@/lib/build-strategy';

interface PlatformState {
  demoMode: boolean;
  previewDeployments: boolean;
  fixPullRequests: boolean;
  backgroundJobs: boolean;
  providers: ProviderCapability[];
  buildpacks: BuildpacksCapability;
  sourceProviders: SourceProviderCap[];
  status: 'idle' | 'loading' | 'ready' | 'error';
  load: () => Promise<void>;
}

export const usePlatformStore = create<PlatformState>((set, get) => ({
  demoMode: false,
  previewDeployments: false,
  fixPullRequests: false,
  backgroundJobs: false,
  providers: normalizeCapabilities(null),
  buildpacks: NO_BUILDPACKS,
  sourceProviders: normalizeSourceProviders(null),
  status: 'idle',

  load: async () => {
    if (get().status === 'loading' || get().status === 'ready') return;
    set({ status: 'loading' });
    try {
      const capabilities = await infrastructureApi.listCapabilities();
      set({
        demoMode: capabilities.demo_mode === true,
        previewDeployments: capabilities.preview_deployments === true,
        fixPullRequests: capabilities.fix_pull_requests === true,
        backgroundJobs: capabilities.background_jobs?.enabled === true,
        providers: normalizeCapabilities(capabilities),
        buildpacks: normalizeBuildpacks(capabilities.buildpacks),
        sourceProviders: normalizeSourceProviders(capabilities.source_providers),
        status: 'ready',
      });
    } catch {
      set({ demoMode: false, previewDeployments: false, status: 'error' });
    }
  },
}));
