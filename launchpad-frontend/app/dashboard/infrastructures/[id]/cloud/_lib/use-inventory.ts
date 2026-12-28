'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import type { FindingGroup, FindingSeverity, Inventory, InventoryCategory, InventoryFindings } from '@/types/inventory';

export const PAGE_SIZE = 50;
const SEARCH_DEBOUNCE_MS = 250;

export type ManagedFilter = 'all' | 'managed' | 'existing';
export type InventoryView = 'inventory' | 'findings' | 'topology';

export interface InventoryFilters {
  view: InventoryView;
  category: InventoryCategory;
  region: string | null;
  managed: ManagedFilter;
  q: string;
  kind: string | null;
  flag: string | null;
  /** Keep only the rows pointing at this row id (a network, a subnet), plus the row itself. */
  relatedTo: string | null;
  /** Column, `-` prefix for descending; the API sorts the cached rows. */
  sort: string | null;
  page: number;
  /** Regions added to the infrastructure's own for this scan. */
  extraRegions: string[];
  /** Findings tab filters. */
  group: FindingGroup | null;
  severity: FindingSeverity | null;
  /** The network the topology view shows. */
  network: string | null;
}

export interface InventoryError {
  code: 'infrastructure_not_connected' | 'discovery_unavailable' | 'discovery_failed' | 'refresh_too_soon' | 'forbidden' | 'not_found' | 'unknown';
  message: string;
  retryAfter?: number;
}

export const DEFAULT_FILTERS: InventoryFilters = {
  view: 'inventory', category: 'networks', region: null, managed: 'all', q: '', kind: null, flag: null, relatedTo: null, sort: null,
  page: 1, extraRegions: [], group: null, severity: null, network: null,
};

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

export function useInventory(infraId: string, initial: Partial<InventoryFilters> = {}) {
  const [filters, setFiltersState] = useState<InventoryFilters>({ ...DEFAULT_FILTERS, ...initial });
  const [debouncedQ, setDebouncedQ] = useState(filters.q);
  const [data, setData] = useState<Inventory | null>(null);
  const [findings, setFindings] = useState<InventoryFindings | null>(null);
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
      kind: filters.kind,
      flag: filters.flag,
      relatedTo: filters.relatedTo,
      sort: filters.sort,
      page: filters.page,
      pageSize: PAGE_SIZE,
      regions: filters.extraRegions,
    }),
    [filters.category, filters.region, filters.managed, filters.kind, filters.flag, filters.relatedTo, filters.sort, filters.page, filters.extraRegions, debouncedQ],
  );

  const findingsQuery = useMemo(
    () => ({
      regions: filters.extraRegions,
      group: filters.group,
      severity: filters.severity,
      region: filters.region,
      managed: filters.managed === 'all' ? null : filters.managed === 'managed',
      page: filters.page,
      pageSize: PAGE_SIZE,
    }),
    [filters.extraRegions, filters.group, filters.severity, filters.region, filters.managed, filters.page],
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
        // The inventory read (with refresh) is the one that touches the account; the findings view
        // reads the same cached snapshot afterwards.
        const result = await infrastructureApi.getInventory(infraId, { ...query, refresh });
        if (id !== requestId.current || result === null) return;
        setData(result);
        setError(null);
        if (filters.view === 'findings') {
          const list = await infrastructureApi.getInventoryFindings(infraId, findingsQuery);
          if (id !== requestId.current) return;
          setFindings(list);
        }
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
    [infraId, query, findingsQuery, filters.view],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  const setFilters = useCallback((patch: Partial<InventoryFilters>) => {
    setFiltersState((prev) => ({ ...prev, page: 1, ...patch }));
  }, []);

  return {
    data,
    findings,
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
