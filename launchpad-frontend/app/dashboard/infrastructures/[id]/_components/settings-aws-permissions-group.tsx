import { Button } from '@/components/ui/button';
import { ShieldCheck } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { isCfnOnboardingEnabled } from '@/lib/onboarding-cloudformation';
import { PolicyState } from '../_lib/policy-state';
import { SettingsGroup, SettingsRow } from './settings-primitives';

type AwsPermissionsGroupProps = {
  infra: Infrastructure;
  policyState: PolicyState;
  onRefreshCfn: () => void;
  onRefreshPolicy: () => void;
};

export function AwsPermissionsGroup({ infra, policyState, onRefreshCfn, onRefreshPolicy }: AwsPermissionsGroupProps) {
  const isCfnManaged = isCfnOnboardingEnabled() && infra.onboarding_method === 'cloudformation';
  return (
    <SettingsGroup title="AWS permissions">
      <SettingsRow
        highlight={policyState.kind === 'stale'}
        title={policyState.title}
        description={policyState.detail}
        action={
          <Button
            variant={policyState.kind === 'stale' ? 'default' : 'outline'}
            size="sm"
            onClick={() => (isCfnManaged ? onRefreshCfn() : onRefreshPolicy())}
          >
            <ShieldCheck className="size-3.5" /> Refresh
          </Button>
        }
      />
    </SettingsGroup>
  );
}
