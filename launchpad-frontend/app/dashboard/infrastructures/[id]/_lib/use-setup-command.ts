import { useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { buildBootstrapEnvExports, getOnboardingMisconfiguration, resolveOnboardingScript, type ResolvedScript } from '@/lib/onboarding-scripts';
import { toast } from 'sonner';
import type { ProviderConsentLink, ProviderConsentStatus } from '@/types/infrastructure';
import { API_GATEWAY_URL } from './constants';

export type SetupCommand = {
  invocation: string;
  misconfig: string | null;
  script: ResolvedScript | null;
  consent?: ProviderConsentLink | null;
  consentStatus?: ProviderConsentStatus | null;
};

export function useSetupCommand(id: string) {
  const [reissuingToken, setReissuingToken] = useState(false);
  const [setupCommand, setSetupCommand] = useState<SetupCommand | null>(null);
  const [setupCommandCopied, setSetupCommandCopied] = useState(false);

  const handleShowSetupCommand = async () => {
    setReissuingToken(true);
    try {
      const reissued = await infrastructureApi.reissueOnboardingToken(id);
      const misconfig = getOnboardingMisconfiguration();
      if (misconfig) {
        setSetupCommand({ invocation: '', misconfig, script: null });
      } else {
        const env = buildBootstrapEnvExports(
          reissued,
          reissued.onboarding_token,
          `${API_GATEWAY_URL}/api/infrastructures/onboarding/callback`,
        );
        const script = resolveOnboardingScript('bootstrap', env, reissued.cloud_provider);
        setSetupCommand({
          invocation: script.invocation, misconfig: null, script,
          consent: reissued.consent, consentStatus: reissued.provider_consent,
        });
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to prepare setup command');
    } finally {
      setReissuingToken(false);
    }
  };

  const closeSetupCommand = () => {
    setSetupCommand(null);
    setSetupCommandCopied(false);
  };

  const copySetupCommand = () => {
    navigator.clipboard.writeText(setupCommand?.invocation ?? '').then(
      () => {
        setSetupCommandCopied(true);
        setTimeout(() => setSetupCommandCopied(false), 2000);
      },
      () => toast.error('Copy failed. Copy it by hand.'),
    );
  };

  return { reissuingToken, setupCommand, setupCommandCopied, handleShowSetupCommand, closeSetupCommand, copySetupCommand };
}
