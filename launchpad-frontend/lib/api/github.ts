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

/** What a deploy of the repository root would do when it has no Dockerfile (buildpacks on). */
export interface SourcePreflight {
  kind: string;
  label: string;
  summary: string;
  deployable: boolean;
  fix: string;
  /** The port Launchpad suggests, when the build decides it (nginx: 8080). */
  port: number | null;
  /** The subfolder to build from, when the project is not at the repository root. */
  build_context: string;
  /** What runs by default for the detected stack, "" where it is not known. */
  commands?: { install: string; build: string; start: string } | null;
  /** The command fields this stack honours: "install", "build", "start". */
  overridable?: string[] | null;
  /** "start_command" when typing a Start command makes an undeployable repository deployable. */
  fixable_by?: '' | 'start_command' | null;
  /** Plain sentences worth reading before deploying, for example a start script without the executable bit. */
  warnings?: string[] | null;
}

export interface GithubRepositoryInfo {
  full_name: string;
  default_branch: string;
  branch: string;
  /** Dockerfiles at the root and one level down, best candidate first. */
  dockerfiles: string[];
  dockerfile_path: string | null;
  /** The port the chosen Dockerfile EXPOSEs, when it says. */
  port: number | null;
  suggested_name: string | null;
  preflight?: SourcePreflight | null;
  /** Variable names from the repository's root .env.example, never their values. */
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
