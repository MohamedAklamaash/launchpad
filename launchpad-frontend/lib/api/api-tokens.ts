import { apiClient } from './client';
import type { ApiToken, CreateApiTokenInput, CreatedApiToken } from '@/lib/api-tokens';

export const apiTokenApi = {
  list: async (): Promise<ApiToken[]> => {
    const { data } = await apiClient.get('/api/api-tokens');
    return data;
  },

  create: async (input: CreateApiTokenInput): Promise<CreatedApiToken> => {
    const { data } = await apiClient.post('/api/api-tokens', input);
    return data;
  },

  revoke: async (id: string): Promise<void> => {
    await apiClient.delete(`/api/api-tokens/${id}`);
  },
};
