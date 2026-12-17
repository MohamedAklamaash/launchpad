'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import type { Inventory, InventoryCategory } from '@/types/inventory';

export const PAGE_SIZE = 50;
const SEARCH_DEBOUNCE_MS = 250;

export type ManagedFilter = 'all' | 'managed' | 'existing';

export interface InventoryFilters {
  category: InventoryCategory;
  region: string | null;
  managed: ManagedFilter;
  q: string;
  page: number;
  /** Regions added to the infrastructure's own for this scan. */
  extraRegions: string[];
}

export interface InventoryError {
  code: 'infrastructure_not_connected' | 'discovery_unavailable' | 'discovery_failed' | 'refresh_too_soon' | 'forbidden' | 'not_found' | 'unknown';
  message: string;
  retryAfter?: number;
}

const DEFAULT_FILTERS: InventoryFilters = { category: 'kubernetes', region: null, managed: 'all', q: '', page: 1, extraRegions: [] };

function toError(err: unknown): InventoryError {
  const e = err as { response?: { status?: number; data?: { error?: string; code?: string; retry_after_seconds?: number } } };
  const status = e.response?.status;
  const code = e.response?.data?.code;
  const message = e.response?.data?.error;
  if (code === 'infrastructure_not_connected' || code === 'discovery_unavailable' || code === 'discovery_failed' || code === 'refresh_too_soon') {
    return { code, message: message ?? 'Could not load the inventory.', retryAfter: e.response?.data?.retry_after_seconds };
  }
  if (status === 403) return { code: 'forbidden', message: message ?? 'Your organization role does not permit this.' };
  if (status === 404) return { code: 'not_found', message: message ?? 'Infrastructure not found.' };
  return { code: 'unknown', message: message ?? 'Could not load the inventory. Try again in a moment.' };
}

export function useInventory(infraId: string) {
  const [filters, setFiltersState] = useState<InventoryFilters>(DEFAULT_FILTERS);
  const [debouncedQ, setDebouncedQ] = useState('');
  const [data, setData] = useState<Inventory | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<InventoryError | null>(null);
  const [refreshError, setRefreshError] = useState<InventoryError | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    const handle = setTimeout(() => setDebouncedQ(filters.q), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(handle);
  }, [filters.q]);

  const query = useMemo(
    () => ({
      category: filters.category,
      region: filters.region,
      managed: filters.managed === 'all' ? null : filters.managed === 'managed',
      q: debouncedQ || null,
      page: filters.page,
      pageSize: PAGE_SIZE,
      regions: filters.extraRegions,
    }),
    [filters.category, filters.region, filters.managed, filters.page, filters.extraRegions, debouncedQ],
  );

  const load = useCallback(
    async (refresh: boolean) => {
      const id = ++requestId.current;
      if (refresh) {
        setRefreshing(true);
        setRefreshError(null);
      } else {
        setLoading(true);
      }
      try {
        const result = await infrastructureApi.getInventory(infraId, { ...query, refresh });
        if (id !== requestId.current || result === null) return;
        setData(result);
        setError(null);
      } catch (err) {
        if (id !== requestId.current) return;
        const parsed = toError(err);
        if (refresh && (parsed.code === 'refresh_too_soon' || parsed.code === 'discovery_failed')) {
          setRefreshError(parsed);
        } else {
          setError(parsed);
        }
      } finally {
        if (id === requestId.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [infraId, query],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  const setFilters = useCallback((patch: Partial<InventoryFilters>) => {
    setFiltersState((prev) => ({ ...prev, page: 1, ...patch }));
  }, []);

  return {
    data,
    loading,
    refreshing,
    error,
    refreshError,
    filters,
    setFilters,
    refresh: () => load(true),
    retry: () => load(false),
  };
}
