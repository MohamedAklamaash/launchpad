import { apiClient } from './client';
import type { FixProposalList, FixPullRequestResult, FixSource } from '@/types/fix-proposals';

function listPath(source: FixSource): string {
  return source.kind === 'application'
    ? `/api/applications/${source.applicationId}/fix-proposals`
    : `/api/applications/sources/${source.provider}/fix-proposals`;
}

function createPath(source: FixSource, fixId: string): string {
  return `${listPath(source)}/${fixId}/pull-request`;
}

export const fixesApi = {
  list: async (source: FixSource): Promise<FixProposalList> => {
    const params =
      source.kind === 'repository'
        ? { url: source.url, ...(source.branch ? { branch: source.branch } : {}), ...(source.buildContext ? { build_context: source.buildContext } : {}) }
        : undefined;
    const { data } = await apiClient.get(listPath(source), { params });
    return data;
  },

  createPullRequest: async (source: FixSource, fixId: string): Promise<FixPullRequestResult> => {
    const body =
      source.kind === 'repository' ? { url: source.url, branch: source.branch, build_context: source.buildContext } : {};
    const { data } = await apiClient.post(createPath(source, fixId), body);
    return data;
  },
};
