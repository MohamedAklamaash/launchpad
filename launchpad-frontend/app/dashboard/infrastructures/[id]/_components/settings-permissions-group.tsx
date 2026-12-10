import { Button } from '@/components/ui/button';
import { ShieldCheck } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { isCfnOnboardingEnabled } from '@/lib/onboarding-cloudformation';
import { adapterFor } from '@/lib/providers';
import { PolicyState } from '../_lib/policy-state';
import { SettingsGroup, SettingsRow } from './settings-primitives';

type PermissionsGroupProps = {
  infra: Infrastructure;
  policyState: PolicyState;
  onRefreshCfn: () => void;
  onRefreshPolicy: () => void;
};

export function isCfnManaged(infra: Infrastructure): boolean {
  return adapterFor(infra.cloud_provider).features.cloudFormation && isCfnOnboardingEnabled() && infra.onboarding_method === 'cloudformation';
}

export function PermissionsGroup({ infra, policyState, onRefreshCfn, onRefreshPolicy }: PermissionsGroupProps) {
  const adapter = adapterFor(infra.cloud_provider);
  return (
    <SettingsGroup title={`${adapter.label} permissions`}>
      <SettingsRow
        highlight={policyState.kind === 'stale'}
        title={policyState.title}
        description={policyState.detail}
        action={
          <Button
            variant={policyState.kind === 'stale' ? 'default' : 'outline'}
            size="sm"
            onClick={() => (isCfnManaged(infra) ? onRefreshCfn() : onRefreshPolicy())}
          >
            <ShieldCheck className="size-3.5" /> Refresh
          </Button>
        }
      />
    </SettingsGroup>
  );
}
