import { Button } from '@/components/ui/button';
import { Terminal, CloudCog, ShieldCheck, RefreshCw } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { isCfnOnboardingEnabled } from '@/lib/onboarding-cloudformation';
import { adapterFor } from '@/lib/providers';
import { fixCard } from '@/lib/failure-fix';
import { ErrorState, Notice } from '@/components/ui/notice';
import { cn } from '@/lib/utils';
import type { PolicyState } from '../_lib/policy-state';
import type { ProvisioningError } from '../_lib/use-provisioning-error';

type StatusBannersProps = {
  infra: Infrastructure;
  isOwner: boolean;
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

/**
 * Everything the owner needs to know about this infrastructure's state, with the next click in
 * the same box: refresh the policy, run the setup script, reprovision. Progress itself is the
 * ProgressSteps above these notices.
 */
export function StatusBanners({
  infra,
  isOwner,
  provisioningError,
  reissuingToken,
  onShowSetupCommand,
  verifyingCfn,
  onCfnVerify,
  policyState,
  onRefreshPermissions,
  canReprovision,
  reprovisioning,
  onReprovision,
}: StatusBannersProps) {
  const adapter = adapterFor(infra.cloud_provider);
  const waitingForScript = infra.status === 'PENDING' && !infra.is_cloud_authenticated;
  return (
    <>
      {isOwner && infra.is_cloud_authenticated && adapter.features.policyRefresh && policyState.kind === 'stale' && (
        <Notice
          tone="warning"
          title={policyState.title}
          action={
            <Button size="sm" onClick={onRefreshPermissions}>
              <ShieldCheck className="size-3.5" /> Refresh {adapter.policy.noun}
            </Button>
          }
        >
          {policyState.detail}
        </Notice>
      )}
      {isOwner && infra.is_cloud_authenticated && adapter.trustMigration?.applies(infra) && (
        <Notice
          title={adapter.trustMigration.title}
          action={
            <Button size="sm" variant="outline" onClick={onRefreshPermissions}>
              <ShieldCheck className="size-3.5" /> {adapter.trustMigration.action}
            </Button>
          }
        >
          {adapter.trustMigration.detail}
        </Notice>
      )}
      {infra.is_mock && (
        <Notice title="Simulated infrastructure">
          No real cloud resources exist. Provisioning, builds and app URLs are placeholders so you can try the flow end to end.
        </Notice>
      )}

      {waitingForScript && (
        <Notice
          title={`Waiting for the setup script to run in your ${adapter.accountNoun}`}
          action={
            isOwner ? (
              <span className="flex flex-wrap items-center gap-2">
                <Button size="sm" onClick={onShowSetupCommand} disabled={reissuingToken}>
                  <Terminal className="size-3.5" /> {reissuingToken ? 'Preparing…' : 'Show the command'}
                </Button>
                {adapter.features.cloudFormation && isCfnOnboardingEnabled() && !infra.is_mock && (
                  <Button variant="outline" size="sm" onClick={onCfnVerify} disabled={verifyingCfn}>
                    <CloudCog className="size-3.5" /> {verifyingCfn ? 'Verifying…' : 'Verify connection'}
                  </Button>
                )}
              </span>
            ) : undefined
          }
        >
          Nothing has been created yet. Run the command in {adapter.accountNoun} <span className="font-mono text-foreground">{infra.code}</span>;
          it grants Launchpad a scoped role and calls back here. Provisioning then starts on its own, usually within a minute.
        </Notice>
      )}
      {infra.status === 'PENDING' && infra.is_cloud_authenticated && (
        <Notice title="Connected. Provisioning is queued">It starts within a minute or two; this page updates on its own.</Notice>
      )}
      {infra.status === 'ERROR' && (
        <ErrorState
          title="Provisioning failed"
          reason={provisioningError?.hint?.reason ?? 'Terraform stopped before the infrastructure was complete. Nothing is left half-running: Launchpad keeps what was created and continues from there on retry.'}
          nextStep={provisioningError?.hint?.next_step ?? (canReprovision ? 'Reprovision retries from where it stopped. If it fails the same way twice, the provisioning logs below show the resource that refused.' : 'An owner of this infrastructure can retry with Reprovision.')}
          code={provisioningError?.hint?.code}
          fix={provisioningError?.hint ? fixCard(provisioningError.hint, 'Provisioning failed') : undefined}
          details={provisioningError?.message ?? undefined}
          action={
            canReprovision ? (
              <Button size="sm" onClick={onReprovision} disabled={reprovisioning}>
                <RefreshCw className={cn('size-3.5', reprovisioning && 'motion-safe:animate-spin')} /> {reprovisioning ? 'Starting…' : 'Reprovision'}
              </Button>
            ) : undefined
          }
        />
      )}
      {infra.status === 'DESTROYING' && (
        <Notice tone="warning" title="Deleting this infrastructure">
          Launchpad is destroying the resources it created in your account. Apps and databases here are being removed; your other
          resources are not touched. This usually takes a few minutes.
        </Notice>
      )}
    </>
  );
}
