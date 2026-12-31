import { apiClient } from './client';
import type { CostHints, NukePlan, NukeReportToken, RunningCosts, TtlState } from '@/types/infrastructure';

export const infrastructureOpsApi = {
  getNukePlan: async (id: string, retainSnapshots: boolean): Promise<NukePlan> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/nuke/plan`, { params: { retain_snapshots: retainSnapshots } });
    return data;
  },

  getCostHints: async (id: string): Promise<CostHints> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/cost-hints`);
    return data;
  },

  getRunningCosts: async (): Promise<RunningCosts> => {
    const { data } = await apiClient.get('/api/infrastructures/running-costs');
    return data;
  },

  setTtl: async (id: string, hours: number | null): Promise<TtlState> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/ttl`, { hours });
    return data;
  },

  extendTtl: async (id: string, hours: number): Promise<TtlState> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/ttl`, { extend_hours: hours });
    return data;
  },

  getNukeReportToken: async (id: string, origin: string): Promise<NukeReportToken> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/nuke/report-token`, { origin });
    return data;
  },

  getTtlDefault: async (): Promise<{ default_ttl_hours: number | null }> => {
    const { data } = await apiClient.get('/api/organizations/ttl-default');
    return data;
  },

  setTtlDefault: async (hours: number | null): Promise<{ default_ttl_hours: number | null }> => {
    const { data } = await apiClient.put('/api/organizations/ttl-default', { default_ttl_hours: hours });
    return data;
  },
};
