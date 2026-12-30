import { apiClient } from './client';
import { githubApi, type GithubRepository, type GithubRepositoryInfo } from './github';

export interface SourceConnection {
  provider: string;
  base_url: string;
  account_label: string;
  created_at?: string;
}

export interface ConnectRequest {
  token: string;
  base_url?: string;
  username?: string;
}

const DEFAULT_PROVIDER = 'github';

export const sourcesApi = {
  listRepositories: (provider: string, q: string): Promise<GithubRepository[]> => {
    if (provider === DEFAULT_PROVIDER) return githubApi.listRepositories(q);
    return apiClient
      .get(`/api/applications/sources/${provider}/repos/`, { params: q ? { q } : {} })
      .then((r) => r.data.repositories);
  },

  repositoryInfo: (provider: string, url: string, branch?: string): Promise<GithubRepositoryInfo> => {
    if (provider === DEFAULT_PROVIDER) return githubApi.repositoryInfo(url, branch);
    return apiClient
      .get(`/api/applications/sources/${provider}/repo-info/`, { params: branch ? { url, branch } : { url } })
      .then((r) => r.data);
  },

  connections: async (): Promise<SourceConnection[]> => {
    const { data } = await apiClient.get('/api/applications/sources/connections');
    return data.connections ?? [];
  },

  startOAuth: async (path: string): Promise<void> => {
    const { data } = await apiClient.post(path);
    window.location.assign(data.url);
  },

  disconnectOAuth: async (path: string): Promise<void> => {
    await apiClient.delete(path);
  },

  connect: async (provider: string, body: ConnectRequest): Promise<SourceConnection> => {
    const { data } = await apiClient.put(`/api/applications/sources/${provider}/connection`, body);
    return data;
  },

  disconnect: async (provider: string, baseUrl?: string): Promise<void> => {
    await apiClient.delete(`/api/applications/sources/${provider}/connection`, { params: baseUrl ? { base_url: baseUrl } : {} });
  },
};
