'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { PageHeader } from '@/components/layout/page-header';
import { Notice, ErrorState } from '@/components/ui/notice';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs';
import { ArrowLeft, ArrowRight, ExternalLink } from 'lucide-react';
import { toast } from 'sonner';
import { LaunchSequence } from '@/components/launch';
import { InfrastructureCreateResponse } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
import { provisionMinutes } from '@/lib/cloud-providers';
import { returnHref, safeReturnPath } from '@/lib/deploy-plan';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { resolveOnboardingScript, getOnboardingMisconfiguration, buildBootstrapEnvExports } from '@/lib/onboarding-scripts';
import {
  isCfnOnboardingEnabled,
  getCfnOnboardingMisconfiguration,
  buildQuickCreateLink,
} from '@/lib/onboarding-cloudformation';
import { API_GATEWAY_URL } from '../_lib/constants';
import { useCopy } from '../_lib/use-copy';
import { useConnectedPoll } from '../_lib/use-connected-poll';
import { useConsentPoll } from '../_lib/use-consent-poll';
import { useAccountSiblings } from '../_lib/use-account-siblings';
import { ScriptOnboardingPanel } from './script-onboarding-panel';
import { ConnectModePicker } from '@/components/connect-mode-picker';
import { CloudFormationOnboardingPanel } from './cloudformation-onboarding-panel';
import { ConsentStep } from './consent-step';

function statusLabel(status: string | undefined): string {
  if (!status) return 'an unexpected state';
  return status[0] + status.slice(1).toLowerCase();
}

function connectedHint(infra: InfrastructureCreateResponse): string {
  const meta = adapterFor(infra.cloud_provider);
  if (infra.is_mock || meta.status === 'beta') return meta.connectedHint;
  const minutes = provisionMinutes(infra.compute_type);
  return minutes
    ? `Provisioning has started and usually takes ${minutes} minutes. It is safe to leave: you get an email when it is ready or if it fails.`
    : meta.connectedHint;
}

export function ConnectAccountView({ createdInfra: initial }: { createdInfra: InfrastructureCreateResponse }) {
  const router = useRouter();
  const { copiedKey, copy } = useCopy();
  const [createdInfra, setCreatedInfra] = useState(initial);
  const [reissuing, setReissuing] = useState(false);
  const connectModes = adapterFor(initial.cloud_provider).onboarding.connectModes;
  const [connectMode, setConnectMode] = useState(connectModes?.default ?? '');
  const poll = useConnectedPoll(createdInfra.id);
  const connected = poll.state === 'connected';
  const meta = adapterFor(createdInfra.cloud_provider);
  const noun = `${meta.accountNoun[0].toUpperCase()}${meta.accountNoun.slice(1)}`;
  const consentCopy = createdInfra.consent ? meta.onboarding.consent : undefined;
  const consentGranted = useConsentPoll(createdInfra.id, Boolean(consentCopy) && !connected);
  const infraHref = `/dashboard/infrastructures/${createdInfra.id}`;
  const [returnPath] = useState(() => safeReturnPath(typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('return')));

  const bootstrapEnv = buildBootstrapEnvExports(
    createdInfra,
    createdInfra.onboarding_token,
    `${API_GATEWAY_URL}/api/infrastructures/onboarding/callback`,
    connectModes ? { connectMode } : undefined,
  );

  const onboardingMisconfig = getOnboardingMisconfiguration();
  let bootstrapScript: ReturnType<typeof resolveOnboardingScript> | null = null;
  if (!onboardingMisconfig) {
    try {
      bootstrapScript = resolveOnboardingScript('bootstrap', bootstrapEnv, meta.id);
    } catch {
      bootstrapScript = null;
    }
  }

  const reissue = async () => {
    setReissuing(true);
    try {
      const fresh = await infrastructureApi.reissueOnboardingToken(createdInfra.id);
      setCreatedInfra({ ...createdInfra, ...fresh });
      toast.success('New command ready. The old token no longer works.');
    } catch (err: unknown) {
      const error = err as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Could not issue a new token');
    } finally {
      setReissuing(false);
    }
  };

  const cfnUiEnabled = meta.features.cloudFormation && isCfnOnboardingEnabled() && !createdInfra.is_mock;

  const {
    siblingsLoading,
    siblingsError,
    loadSiblings,
    cfnAccountState,
    siblingsResolved,
    recommendedComputeType,
    mergedExternalIds,
    cfnStackName,
  } = useAccountSiblings(createdInfra, cfnUiEnabled);

  const cfnMisconfig = getCfnOnboardingMisconfiguration();
  const quickCreate = !cfnMisconfig
    ? buildQuickCreateLink({
      computeType: recommendedComputeType,
      externalIds: mergedExternalIds,
      platformAccountId: createdInfra.platform_account_id ?? '',
      platformUser: createdInfra.platform_user ?? '',
    })
    : null;

  const scriptPanel = (
    <>
      {connectModes && !connected && (
        <ConnectModePicker providerId={meta.id} modes={connectModes} value={connectMode} onChange={setConnectMode} />
      )}
      <ScriptOnboardingPanel
      createdInfra={createdInfra}
      poll={poll}
      onboardingMisconfig={onboardingMisconfig}
      bootstrapScript={bootstrapScript}
      copiedKey={copiedKey}
      copy={copy}
      reissuing={reissuing}
      onReissue={reissue}
    />
    </>
  );

  return (
    <div className="reveal mx-auto w-full max-w-2xl space-y-6">
      <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
        <ArrowLeft className="size-3.5" /> Back
      </button>

      <LaunchSequence current={connected ? 'provision' : 'connect'} />

      <PageHeader
        className="mb-0"
        title={`Connect your ${meta.accountNoun}`}
        description={
          cfnUiEnabled ? (
            <>Finish connecting account <span className="font-mono text-foreground">{createdInfra.code}</span> with the shell command or a CloudFormation stack. Provisioning starts on its own once either one finishes.</>
          ) : (
            <>
              Open {meta.cloudShellUrl ? (
                <a href={meta.cloudShellUrl} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 font-medium text-foreground hover:underline">
                  {meta.cloudShell} <ExternalLink className="size-3" aria-hidden="true" />
                </a>
              ) : (
                <>{meta.credentialsHint} <span className="font-mono text-foreground">{createdInfra.code}</span></>
              )}
              {meta.cloudShellUrl && <> signed in to <span className="font-mono text-foreground">{createdInfra.code}</span></>}, paste the command and press Enter.
              It already has the tools the script needs. This page notices when the script calls back.
            </>
          )
        }
      />

      {connected && (
        <Notice
          tone="success"
          title={`${noun} connected`}
          action={
            returnPath ? (
              <div className="flex flex-wrap gap-2">
                <Button size="sm" onClick={() => router.push(returnHref(returnPath, createdInfra.id))}>Continue deploying</Button>
                <Button size="sm" variant="outline" onClick={() => router.push(infraHref)}>View infrastructure</Button>
              </div>
            ) : (
              <Button size="sm" onClick={() => router.push(infraHref)}>View infrastructure</Button>
            )
          }
        >
          {connectedHint(createdInfra)}
        </Notice>
      )}

      {poll.state === 'failed' && (
        <ErrorState
          title="The connection did not go through"
          reason={`The infrastructure moved to ${statusLabel(poll.failedStatus)} without ever authenticating, so the script did not finish.`}
          nextStep="The infrastructure page shows the reason and lets you retry or delete it."
          action={<Link href={infraHref} className={buttonVariants({ size: 'sm', variant: 'outline' })}>Open the infrastructure page</Link>}
        />
      )}

      {cfnUiEnabled ? (
        <Tabs defaultValue="script" className="w-full">
          <TabsList className="w-full">
            <TabsTrigger value="script" className="flex-1">Script</TabsTrigger>
            <span title={!siblingsResolved ? 'Checking this AWS account’s onboarding status…' : cfnAccountState === 'script_sibling' ? 'This AWS account already uses the shell-script onboarding method. Use the Script tab instead.' : undefined} className="flex-1">
              <TabsTrigger value="cloudformation" disabled={!siblingsResolved || cfnAccountState === 'script_sibling'} className="w-full">
                CloudFormation
              </TabsTrigger>
            </span>
          </TabsList>

          {siblingsResolved && cfnAccountState === 'script_sibling' && (
            <p className="px-1 pt-2 text-xs text-muted-foreground">
              This AWS account already uses the shell-script onboarding method. An account picks one method
              for life. Use the Script tab above instead.
            </p>
          )}

          <TabsContent value="script" className="space-y-4 pt-4">
            {scriptPanel}
          </TabsContent>

          <TabsContent value="cloudformation" className="space-y-4 pt-4">
            <CloudFormationOnboardingPanel
              createdInfra={createdInfra}
              accountState={cfnAccountState}
              siblingsLoading={siblingsLoading || !siblingsResolved}
              siblingsError={siblingsError}
              onRetry={loadSiblings}
              misconfig={cfnMisconfig}
              quickCreate={quickCreate}
              recommendedComputeType={recommendedComputeType}
              mergedExternalIds={mergedExternalIds}
              cfnStackName={cfnStackName}
              copiedKey={copiedKey}
              copy={copy}
            />
          </TabsContent>
        </Tabs>
      ) : (
        <>
          {consentCopy && createdInfra.consent && (
            <ConsentStep link={createdInfra.consent} copy={consentCopy} granted={consentGranted || connected} />
          )}
          {scriptPanel}
        </>
      )}

      {!connected && (
        <p className="text-xs text-muted-foreground">
          You can leave this page. The command stays available on the infrastructure page under <span className="font-medium text-foreground">Show setup command</span>.{' '}
          <Link href={infraHref} className="inline-flex items-center gap-1 font-medium text-foreground hover:underline">
            Go to the infrastructure page <ArrowRight className="size-3" aria-hidden="true" />
          </Link>
        </p>
      )}
    </div>
  );
}
