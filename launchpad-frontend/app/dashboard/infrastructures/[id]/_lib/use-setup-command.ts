import { useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { buildBootstrapEnvExports, getOnboardingMisconfiguration, resolveOnboardingScript, type ResolvedScript } from '@/lib/onboarding-scripts';
import { adapterFor } from '@/lib/providers';
import { toast } from 'sonner';
import type { ProviderConsentLink, ProviderConsentStatus } from '@/types/infrastructure';
import { API_GATEWAY_URL } from './constants';

export type SetupCommand = {
  invocation: string;
  misconfig: string | null;
  script: ResolvedScript | null;
  consent?: ProviderConsentLink | null;
  consentStatus?: ProviderConsentStatus | null;
  /** The connect mode the command was rendered for, when the provider offers a choice. */
  connectMode?: string;
};

type Reissued = Awaited<ReturnType<typeof infrastructureApi.reissueOnboardingToken>>;

function render(reissued: Reissued, connectMode: string | undefined): SetupCommand {
  const modes = adapterFor(reissued.cloud_provider).onboarding.connectModes;
  const mode = modes ? (connectMode ?? reissued.provider_identity?.connect_mode ?? modes.default) : undefined;
  const env = buildBootstrapEnvExports(
    reissued,
    reissued.onboarding_token,
    `${API_GATEWAY_URL}/api/infrastructures/onboarding/callback`,
    mode ? { connectMode: mode } : undefined,
  );
  const script = resolveOnboardingScript('bootstrap', env, reissued.cloud_provider);
  return {
    invocation: script.invocation, misconfig: null, script,
    consent: reissued.consent, consentStatus: reissued.provider_consent, connectMode: mode,
  };
}

export function useSetupCommand(id: string) {
  const [reissuingToken, setReissuingToken] = useState(false);
  const [setupCommand, setSetupCommand] = useState<SetupCommand | null>(null);
  const [reissued, setReissued] = useState<Reissued | null>(null);
  const [setupCommandCopied, setSetupCommandCopied] = useState(false);

  const handleShowSetupCommand = async () => {
    setReissuingToken(true);
    try {
      const fresh = await infrastructureApi.reissueOnboardingToken(id);
      const misconfig = getOnboardingMisconfiguration();
      if (misconfig) {
        setSetupCommand({ invocation: '', misconfig, script: null });
      } else {
        setReissued(fresh);
        setSetupCommand(render(fresh, undefined));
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
    setReissued(null);
    setSetupCommandCopied(false);
  };

  /** Re-renders the same one-time token's command for another connect mode; no new token. */
  const setConnectMode = (mode: string) => {
    if (reissued) setSetupCommand(render(reissued, mode));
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

  return { reissuingToken, setupCommand, setupCommandCopied, handleShowSetupCommand, closeSetupCommand, copySetupCommand, setConnectMode };
}
