import { apiClient } from './client';

export interface GithubRepository {
  full_name: string;
  html_url: string;
  default_branch: string;
  private: boolean;
  description: string;
  pushed_at: string | null;
  source?: string;
  source_label?: string;
}

export interface SourcePreflight {
  kind: string;
  label: string;
  summary: string;
  deployable: boolean;
  fix: string;
  port: number | null;
  build_context: string;
  commands?: { install: string; build: string; start: string } | null;
  overridable?: string[] | null;
  fixable_by?: '' | 'start_command' | null;
  warnings?: string[] | null;
}

export interface GithubRepositoryInfo {
  full_name: string;
  default_branch: string;
  branch: string;
  dockerfiles: string[];
  dockerfile_path: string | null;
  port: number | null;
  suggested_name: string | null;
  preflight?: SourcePreflight | null;
  env_keys?: string[];
}

export const githubApi = {
  listRepositories: async (q: string): Promise<GithubRepository[]> => {
    const { data } = await apiClient.get('/api/applications/github/repos', { params: q ? { q } : {} });
    return data.repositories;
  },

  repositoryInfo: async (url: string, branch?: string): Promise<GithubRepositoryInfo> => {
    const { data } = await apiClient.get('/api/applications/github/repo-info', { params: branch ? { url, branch } : { url } });
    return data;
  },
};
