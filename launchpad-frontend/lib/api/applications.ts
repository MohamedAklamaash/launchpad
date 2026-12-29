import { apiClient } from './client';

export interface WebhookSecret {
  webhook_url: string;
  secret: string;
  instructions: string;
  provider?: string;
  registered?: boolean;
}
import {
  Application,
  ApplicationCreate,
  ApplicationUpdate,
  AppMetricsRange,
  AppMetricsResponse,
  BuildLogsQuery,
  BuildLogsResponse,
  CronPreview,
  JobRunsResponse,
  Deployment,
  PrPreview,
  RollbackPreview,
  RuntimeLogsQuery,
  RuntimeLogsResponse,
} from '@/types/application';

export const applicationApi = {
  list: async (infrastructureId: string): Promise<Application[]> => {
    const { data } = await apiClient.get(`/api/applications/?infrastructure_id=${infrastructureId}`);
    return data;
  },

  get: async (id: string): Promise<Application> => {
    const { data } = await apiClient.get(`/api/applications/${id}`);
    return data;
  },

  create: async (payload: ApplicationCreate): Promise<Application> => {
    const { data } = await apiClient.post('/api/applications/', payload);
    return data;
  },

  update: async (id: string, payload: ApplicationUpdate): Promise<Application> => {
    const { data } = await apiClient.patch(`/api/applications/${id}/update`, payload);
    return data;
  },

  delete: async (id: string): Promise<void> => {
    await apiClient.delete(`/api/applications/${id}`);
  },

  deploy: async (id: string): Promise<void> => {
    await apiClient.post(`/api/applications/${id}/deploy`);
  },

  sleep: async (id: string): Promise<void> => {
    await apiClient.post(`/api/applications/${id}/sleep`);
  },

  wake: async (id: string): Promise<void> => {
    await apiClient.post(`/api/applications/${id}/wake`);
  },

  cronPreview: async (schedule: string, timezone: string): Promise<CronPreview> => {
    const { data } = await apiClient.post('/api/applications/cron-preview', { schedule, timezone });
    return data;
  },

  runs: async (id: string, limit = 10): Promise<JobRunsResponse> => {
    const { data } = await apiClient.get(`/api/applications/${id}/runs`, { params: { limit } });
    return data;
  },

  rotateWebhookSecret: async (id: string): Promise<WebhookSecret> => {
    const { data } = await apiClient.post(`/api/applications/${id}/webhook-secret`);
    return data;
  },

  listPreviews: async (id: string): Promise<PrPreview[]> => {
    const { data } = await apiClient.get(`/api/applications/${id}/previews`);
    return data;
  },

  deletePreview: async (id: string, previewId: string): Promise<void> => {
    await apiClient.delete(`/api/applications/${id}/previews/${previewId}`);
  },

  listDeployments: async (id: string): Promise<Deployment[]> => {
    const { data } = await apiClient.get(`/api/applications/${id}/deployments`);
    return data;
  },

  getRollbackPreview: async (id: string, deploymentId: string): Promise<RollbackPreview> => {
    const { data } = await apiClient.get(`/api/applications/${id}/deployments/${deploymentId}/preview`);
    return data;
  },

  rollback: async (id: string, deploymentId: string): Promise<void> => {
    await apiClient.post(`/api/applications/${id}/deployments/${deploymentId}/rollback`);
  },

  resumeAutoDeploy: async (id: string): Promise<void> => {
    await apiClient.post(`/api/applications/${id}/resume-auto-deploy`);
  },

  logs: async (id: string, params: RuntimeLogsQuery): Promise<RuntimeLogsResponse> => {
    const { data } = await apiClient.get(`/api/applications/${id}/logs`, { params });
    return data;
  },

  buildLogs: async (id: string, deploymentId: string, params: BuildLogsQuery): Promise<BuildLogsResponse> => {
    const { data } = await apiClient.get(`/api/applications/${id}/deployments/${deploymentId}/build-logs`, { params });
    return data;
  },

  currentBuildLogs: async (id: string, params: BuildLogsQuery): Promise<BuildLogsResponse> => {
    const { data } = await apiClient.get(`/api/applications/${id}/build-logs/current`, { params });
    return data;
  },

  metrics: async (id: string, range: AppMetricsRange): Promise<AppMetricsResponse> => {
    const { data } = await apiClient.get(`/api/applications/${id}/metrics`, { params: { range } });
    return data;
  },
};
