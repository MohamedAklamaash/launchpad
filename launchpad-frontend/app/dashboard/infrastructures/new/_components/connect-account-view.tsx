'use client';

import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/layout/page-header';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs';
import { ArrowLeft, ArrowRight, Check } from 'lucide-react';
import { LaunchSequence } from '@/components/launch';
import { InfrastructureCreateResponse } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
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
import { CloudFormationOnboardingPanel } from './cloudformation-onboarding-panel';
import { ConsentStep } from './consent-step';

export function ConnectAccountView({ createdInfra }: { createdInfra: InfrastructureCreateResponse }) {
  const router = useRouter();
  const { copiedKey, copy } = useCopy();
  const connected = useConnectedPoll(createdInfra.id);
  const meta = adapterFor(createdInfra.cloud_provider);
  const consentCopy = createdInfra.consent ? meta.onboarding.consent : undefined;
  const consentGranted = useConsentPoll(createdInfra.id, Boolean(consentCopy) && !connected);

  const bootstrapEnv = buildBootstrapEnvExports(
    createdInfra,
    createdInfra.onboarding_token,
    `${API_GATEWAY_URL}/api/infrastructures/onboarding/callback`,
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

  return (
    <div className="reveal mx-auto w-full max-w-2xl space-y-6">
      <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
        <ArrowLeft className="size-3.5" /> Back
      </button>

      <LaunchSequence current="connect" />

      <PageHeader
        title={`Connect your ${meta.accountNoun}`}
        description={
          cfnUiEnabled ? (
            <>Finish onboarding account <span className="font-mono text-foreground">{createdInfra.code}</span> with the shell script or a CloudFormation stack. Provisioning starts on its own once either one finishes.</>
          ) : (
            <>Run this command in {meta.credentialsHint} <span className="font-mono text-foreground">{createdInfra.code}</span>. {meta.cloudShell} already has the tools it needs. Provisioning starts on its own once the script finishes.</>
          )
        }
      />

      {!connected && (
        <div role="status" className="flex items-center gap-3 rounded-lg border border-border bg-surface-1 px-4 py-3">
          <span className="relative flex size-2.5 shrink-0" aria-hidden="true">
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-brand/60 motion-reduce:hidden" />
            <span className="relative inline-flex size-2.5 rounded-full bg-brand" />
          </span>
          <p className="text-sm text-muted-foreground">
            Waiting for the script to connect <span className="font-mono text-foreground">{createdInfra.code}</span>. This page updates on its own.
          </p>
        </div>
      )}

      {connected && (
        <div role="status" className="flex items-start gap-3 rounded-lg border border-success/30 bg-success/10 p-4">
          <Check className="mt-0.5 size-4 shrink-0 text-success" />
          <div className="flex-1 space-y-1">
            <p className="text-sm font-medium text-foreground">{meta.accountNoun[0].toUpperCase() + meta.accountNoun.slice(1)} connected</p>
            <p className="text-xs text-muted-foreground">
              {meta.connectedHint}
            </p>
          </div>
          <Button size="sm" onClick={() => router.push(`/dashboard/infrastructures/${createdInfra.id}`)}>View infrastructure</Button>
        </div>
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
            <ScriptOnboardingPanel
              createdInfra={createdInfra}
              onboardingMisconfig={onboardingMisconfig}
              bootstrapScript={bootstrapScript}
              copiedKey={copiedKey}
              copy={copy}
            />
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
        <ScriptOnboardingPanel
          createdInfra={createdInfra}
          onboardingMisconfig={onboardingMisconfig}
          bootstrapScript={bootstrapScript}
          copiedKey={copiedKey}
          copy={copy}
        />
        </>
      )}

      <div className="flex gap-2 pt-1">
        <Button size="lg" onClick={() => router.push(`/dashboard/infrastructures/${createdInfra.id}`)}>
          Track provisioning
          <ArrowRight className="size-4" />
        </Button>
      </div>
    </div>
  );
}
