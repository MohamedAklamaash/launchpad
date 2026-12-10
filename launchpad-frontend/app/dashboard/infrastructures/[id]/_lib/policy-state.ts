import { Infrastructure } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';

export type PolicyState = { kind: 'unknown' | 'unrecorded' | 'stale' | 'current'; title: string; detail: string };

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function getPolicyState(infra: Infrastructure | null): PolicyState {
  const adapter = adapterFor(infra?.cloud_provider);
  const { noun, denial } = adapter.policy;
  const refreshTitle = `Refresh ${noun}`;
  const applied = infra?.policy_version;
  const required = infra?.required_policy_version;
  if (applied === undefined || required === undefined || required === null) {
    return {
      kind: 'unknown',
      title: refreshTitle,
      detail: `Re-apply the latest ${noun} if actions start failing with ${denial}.`,
    };
  }
  if (applied === null) {
    return {
      kind: 'unrecorded',
      title: refreshTitle,
      detail: `Launchpad hasn't recorded which ${noun} version this ${adapter.accountNoun} holds. Run the refresh once to record it (required: v${required}).`,
    };
  }
  if (applied < required) {
    return {
      kind: 'stale',
      title: `${capitalize(noun)} out of date`,
      detail: `Your ${adapter.accountNoun} has ${noun} v${applied}; Launchpad now requires v${required}. Re-run the script before your next deploy.`,
    };
  }
  return {
    kind: 'current',
    title: refreshTitle,
    detail: `${capitalize(noun)} v${applied} is current. Re-apply it if actions start failing with ${denial}.`,
  };
}
