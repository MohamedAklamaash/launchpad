'use client';

import { create } from 'zustand';
import { applicationApi } from '@/lib/api/applications';
import { databaseApi } from '@/lib/api/databases';
import { infrastructureApi } from '@/lib/api/infrastructures';
import type { Application } from '@/types/application';
import type { ManagedDatabase } from '@/types/database';
import type { Infrastructure } from '@/types/infrastructure';

const FRESH_MS = 60_000;

export interface CatalogDatabase extends ManagedDatabase {
  infrastructure_id: string;
}

interface CatalogState {
  infrastructures: Infrastructure[];
  applications: Application[];
  databases: CatalogDatabase[];
  status: 'idle' | 'loading' | 'ready' | 'error';
  loadedAt: number;
  /** Everything the palette can jump to, fetched once a minute at most. */
  load: (force?: boolean) => Promise<void>;
}

export const useCatalogStore = create<CatalogState>((set, get) => ({
  infrastructures: [],
  applications: [],
  databases: [],
  status: 'idle',
  loadedAt: 0,

  load: async (force = false) => {
    const { status, loadedAt } = get();
    if (status === 'loading') return;
    if (!force && status === 'ready' && Date.now() - loadedAt < FRESH_MS) return;
    set({ status: 'loading' });
    try {
      const infrastructures = await infrastructureApi.list();
      const [appLists, dbLists] = await Promise.all([
        Promise.all(infrastructures.map((i) => applicationApi.list(i.id).catch(() => [] as Application[]))),
        Promise.all(infrastructures.map((i) => databaseApi.list(i.id).catch(() => [] as ManagedDatabase[]))),
      ]);
      set({
        infrastructures,
        applications: appLists.flatMap((list, idx) => list.map((a) => ({ ...a, infrastructure_id: infrastructures[idx].id }))),
        databases: dbLists.flatMap((list, idx) => list.map((d) => ({ ...d, infrastructure_id: infrastructures[idx].id }))),
        status: 'ready',
        loadedAt: Date.now(),
      });
    } catch {
      set({ status: 'error' });
    }
  },
}));
