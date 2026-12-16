'use client';

import { ProgressSteps } from '@/components/ui/progress-steps';
import { ProvisioningLogsPanel } from '@/components/provisioning-logs-panel';
import { provisionMinutes } from '@/lib/cloud-providers';
import type { Infrastructure } from '@/types/infrastructure';
import { infraTimeline, provisioningInFlight } from '../_lib/infra-timeline';
import { StatusBanners } from './status-banners';
import type { PolicyState } from '../_lib/policy-state';
import type { ProvisioningError } from '../_lib/use-provisioning-error';

type Props = {
  infra: Infrastructure;
  isOwner: boolean;
  userEmail?: string | null;
  provisioningError: ProvisioningError | null;
  reissuingToken: boolean;
  onShowSetupCommand: () => void;
  verifyingCfn: boolean;
  onCfnVerify: () => void;
  policyState: PolicyState;
  onRefreshPermissions: () => void;
  canReprovision: boolean;
  reprovisioning: boolean;
  onReprovision: () => void;
};

function leaveNote(infra: Infrastructure, email: string | null | undefined): string | undefined {
  if (!provisioningInFlight(infra)) return undefined;
  if (infra.is_mock) return 'Simulated: ready in a few seconds.';
  return `Safe to leave this page. ${email ? `We email ${email}` : 'You get an email'} when it is ready or if it fails.`;
}

/**
 * Where setup is, how long it has been running and usually takes, what to do next, and the
 * Terraform log while it matters: open under the progress while provisioning runs or after it
 * failed, folded away at the bottom of the page otherwise.
 */
export function ProvisioningProgress({ infra, isOwner, userEmail, policyState, onRefreshPermissions, ...banners }: Props) {
  const steps = infraTimeline(infra);
  const inFlight = provisioningInFlight(infra);
  const logsHere = isOwner && (inFlight || infra.status === 'ERROR');
  return (
    <>
      {steps && (
        <ProgressSteps
          steps={steps}
          label="Setup progress"
          startedAt={infra.status === 'PROVISIONING' || infra.status === 'UPDATING' ? infra.updated_at : null}
          etaMinutes={infra.is_mock ? null : provisionMinutes(infra.compute_type)}
          note={leaveNote(infra, userEmail)}
        />
      )}
      <StatusBanners infra={infra} isOwner={isOwner} policyState={policyState} onRefreshPermissions={onRefreshPermissions} {...banners} />
      {logsHere && <ProvisioningLogsPanel infraId={infra.id} status={infra.status} connected={infra.is_cloud_authenticated} defaultOpen />}
    </>
  );
}

export { provisioningInFlight };
