import { Button } from '@/components/ui/button';
import { Terminal, CloudCog, ShieldCheck } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { isCfnOnboardingEnabled } from '@/lib/onboarding-cloudformation';
import { adapterFor } from '@/lib/providers';
import { provisionMinutes } from '@/lib/cloud-providers';
import { Banner, Dot } from './banner';
import type { PolicyState } from '../_lib/policy-state';
import { FailureHintText } from '@/components/failure-hint';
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
};

export function StatusBanners({ infra, isOwner, provisioningError, reissuingToken, onShowSetupCommand, verifyingCfn, onCfnVerify, policyState, onRefreshPermissions }: StatusBannersProps) {
  const adapter = adapterFor(infra.cloud_provider);
  return (
    <>
      {isOwner && infra.is_cloud_authenticated && adapter.features.policyRefresh && policyState.kind === 'stale' && (
        <Banner tone="warning">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <p className="font-medium">{policyState.title}</p>
              <p className="text-xs text-muted-foreground">{policyState.detail}</p>
            </div>
            <Button size="sm" onClick={onRefreshPermissions}>
              <ShieldCheck className="size-3.5" /> Refresh {adapter.policy.noun}
            </Button>
          </div>
        </Banner>
      )}
      {isOwner && infra.is_cloud_authenticated && adapter.trustMigration?.applies(infra) && (
        <section aria-labelledby="trust-migration-title">
          <Banner>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 space-y-1">
                <h2 id="trust-migration-title" className="text-sm font-medium">{adapter.trustMigration.title}</h2>
                <p className="text-xs text-muted-foreground">{adapter.trustMigration.detail}</p>
              </div>
              <Button size="sm" variant="outline" onClick={onRefreshPermissions}>
                <ShieldCheck className="size-3.5" /> {adapter.trustMigration.action}
              </Button>
            </div>
          </Banner>
        </section>
      )}
      {infra.is_mock && (
        <Banner>
          This is a simulated infrastructure. No real cloud resources exist, and the app URLs are placeholders.
        </Banner>
      )}

      {infra.status === 'PENDING' && !infra.is_cloud_authenticated && (
        <Banner>
          <div className="flex items-start gap-3">
            <Dot tone="brand" pulse />
            <div className="space-y-2.5">
              <p>
                Waiting for the setup script to run in {adapterFor(infra.cloud_provider).accountNoun} <span className="font-mono">{infra.code}</span>.
                Provisioning starts on its own once it finishes.
              </p>
              {isOwner && (
                <div className="flex flex-wrap items-center gap-2">
                  <Button variant="outline" size="sm" onClick={onShowSetupCommand} disabled={reissuingToken}>
                    <Terminal className="size-3.5" /> {reissuingToken ? 'Preparing…' : 'Show setup command'}
                  </Button>
                  {adapterFor(infra.cloud_provider).features.cloudFormation && isCfnOnboardingEnabled() && !infra.is_mock && (
                    <Button variant="outline" size="sm" onClick={onCfnVerify} disabled={verifyingCfn}>
                      <CloudCog className="size-3.5" /> {verifyingCfn ? 'Verifying…' : 'Verify connection'}
                    </Button>
                  )}
                </div>
              )}
            </div>
          </div>
        </Banner>
      )}
      {infra.status === 'PENDING' && infra.is_cloud_authenticated && (
        <Banner>
          <div className="flex items-start gap-3">
            <Dot tone="brand" pulse />
            <p>Provisioning is queued and will start shortly.</p>
          </div>
        </Banner>
      )}
      {infra.status === 'PROVISIONING' && (
        <Banner>
          <div className="flex items-start gap-3">
            <Dot tone="brand" pulse />
            <p>
              Launchpad is building your cloud infrastructure.
              {!infra.is_mock && provisionMinutes(infra.compute_type) && ` This usually takes ${provisionMinutes(infra.compute_type)} minutes.`}{' '}The provisioning logs below show live progress.
            </p>
          </div>
        </Banner>
      )}
      {infra.status === 'ERROR' && (
        <Banner tone="error">
          <p>Provisioning failed. Use <span className="font-medium">Reprovision</span> to retry.</p>
          {provisioningError?.hint && <FailureHintText hint={provisioningError.hint} />}
          {provisioningError?.message && (
            <pre tabIndex={0} aria-label="Provisioning error" className="mt-2 max-h-40 overflow-auto rounded-md border border-border bg-card/60 px-3 py-2 whitespace-pre-wrap break-words font-mono text-xs text-muted-foreground">{provisioningError.message}</pre>
          )}
        </Banner>
      )}
      {infra.status === 'DESTROYING' && (
        <Banner tone="warning">
          <div className="flex items-start gap-3">
            <Dot tone="warning" pulse />
            <p>Launchpad is destroying the cloud resources for this infrastructure.</p>
          </div>
        </Banner>
      )}
    </>
  );
}
