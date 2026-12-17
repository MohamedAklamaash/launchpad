import { apiClient } from './client';
import type { Inventory, InventoryQuery, InventorySummary } from '@/types/inventory';
import { AwsComputeType, CfnRefreshResponse, CfnVerifyResponse, Infrastructure, InfrastructureCosts, InfrastructureCreate, InfrastructureCreateResponse, NukeStatus, ProvisioningLogs } from '@/types/infrastructure';

export interface AwsRegion {
  value: string;
  label: string;
}

export interface ComputeCapability {
  value: AwsComputeType;
  label: string;
  enabled: boolean;
}

export interface PlatformCapabilities {
  compute_types?: ComputeCapability[];
  providers?: unknown[];
  demo_mode?: boolean;
}

export const infrastructureApi = {
  list: async (): Promise<Infrastructure[]> => {
    const { data } = await apiClient.get('/api/infrastructures/');
    return data;
  },

  get: async (id: string): Promise<Infrastructure> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}`);
    return data;
  },

  create: async (payload: InfrastructureCreate): Promise<InfrastructureCreateResponse> => {
    const { data } = await apiClient.post('/api/infrastructures/', payload);
    return data;
  },

  delete: async (id: string): Promise<void> => {
    await apiClient.delete(`/api/infrastructures/${id}`);
  },

  removeUser: async (infraId: string, userId: string): Promise<void> => {
    await apiClient.delete(`/api/infrastructures/${infraId}/users/${userId}`);
  },

  updateConfig: async (id: string, payload: { name?: string; max_cpu?: number; max_memory?: number }): Promise<Infrastructure> => {
    const { data } = await apiClient.patch(`/api/infrastructures/${id}/update`, payload);
    return data;
  },

  reprovision: async (id: string): Promise<void> => {
    await apiClient.post(`/api/infrastructures/${id}/reprovision`);
  },

  reissueOnboardingToken: async (id: string): Promise<InfrastructureCreateResponse> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/reissue-token`);
    return data;
  },

  getLogs: async (id: string): Promise<ProvisioningLogs> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/logs`);
    return data;
  },

  downloadEvidencePack: async (id: string): Promise<Blob> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/evidence-pack`, {
      responseType: 'blob',
    });
    return data;
  },

  downloadExitExport: async (id: string): Promise<Blob> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/exit-export`, {
      responseType: 'blob',
    });
    return data;
  },

  completeExit: async (id: string): Promise<{ status: number; data: { status: string; dns_teardown: string; message?: string } }> => {
    const response = await apiClient.post(`/api/infrastructures/${id}/exit`, { confirm: true });
    return { status: response.status, data: response.data };
  },

  getCosts: async (id: string, months: number = 1): Promise<InfrastructureCosts> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/costs`, { params: { months } });
    return data;
  },

  getInventory: async (id: string, query: InventoryQuery = {}): Promise<Inventory | null> => {
    const params: Record<string, string | number> = {};
    if (query.refresh) params.refresh = 1;
    if (query.cachedOnly) params.cached = 1;
    if (query.regions?.length) params.regions = query.regions.join(',');
    if (query.category) params.category = query.category;
    if (query.region) params.region = query.region;
    if (query.managed !== undefined && query.managed !== null) params.managed = query.managed ? 'true' : 'false';
    if (query.q) params.q = query.q;
    if (query.page) params.page = query.page;
    if (query.pageSize) params.page_size = query.pageSize;
    const response = await apiClient.get(`/api/infrastructures/${id}/inventory`, { params });
    // cached=1 with nothing fresh is a 204: the caller decides whether to trigger a read.
    return response.status === 204 ? null : response.data;
  },

  getInventorySummary: async (): Promise<InventorySummary> => {
    const { data } = await apiClient.get('/api/infrastructures/inventory-summary');
    return data;
  },

  listRegions: async (): Promise<AwsRegion[]> => {
    const { data } = await apiClient.get('/api/aws/regions');
    return data;
  },

  listCapabilities: async (): Promise<PlatformCapabilities> => {
    const { data } = await apiClient.get('/api/infrastructures/capabilities');
    return data;
  },

  issueScriptApiKey: async (): Promise<{ api_key: string }> => {
    const { data } = await apiClient.post('/api/infrastructures/script-api-key');
    return data;
  },

  startNuke: async (id: string, confirmName: string, retainSnapshots = false): Promise<NukeStatus> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/nuke`, { confirm_name: confirmName, retain_snapshots: retainSnapshots });
    return data;
  },

  getNukeStatus: async (id: string): Promise<NukeStatus> => {
    const { data } = await apiClient.get(`/api/infrastructures/${id}/nuke`);
    return data;
  },

  cfnVerify: async (id: string): Promise<CfnVerifyResponse> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/cfn-verify`);
    return data;
  },

  cfnRefresh: async (id: string): Promise<CfnRefreshResponse> => {
    const { data } = await apiClient.post(`/api/infrastructures/${id}/cfn-refresh`);
    return data;
  },
};
