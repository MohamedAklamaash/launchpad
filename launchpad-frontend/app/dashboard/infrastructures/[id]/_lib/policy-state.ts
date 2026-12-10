import { Infrastructure } from '@/types/infrastructure';

export type PolicyState = { kind: 'unknown' | 'unrecorded' | 'stale' | 'current'; title: string; detail: string };

export function getPolicyState(infra: Infrastructure | null): PolicyState {
  const applied = infra?.policy_version;
  const required = infra?.required_policy_version;
  if (applied === undefined || required === undefined || required === null) {
    return {
      kind: 'unknown',
      title: 'Refresh IAM Policy',
      detail: 'Re-apply the latest deployment policy if actions start failing with AccessDenied.',
    };
  }
  if (applied === null) {
    return {
      kind: 'unrecorded',
      title: 'Refresh IAM Policy',
      detail: `Launchpad hasn't recorded which policy version this account holds. Run the refresh once to record it (required: v${required}).`,
    };
  }
  if (applied < required) {
    return {
      kind: 'stale',
      title: 'IAM policy out of date',
      detail: `Your account has policy v${applied}; Launchpad now requires v${required}. Re-run the script before your next deploy.`,
    };
  }
  return {
    kind: 'current',
    title: 'Refresh IAM Policy',
    detail: `Policy v${applied} is current. Re-apply it if actions start failing with AccessDenied.`,
  };
}
