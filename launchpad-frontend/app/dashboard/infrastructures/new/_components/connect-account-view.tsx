'use client';

import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/layout/page-header';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs';
import { ArrowLeft, ArrowRight, Check } from 'lucide-react';
import { LaunchSequence } from '@/components/launch';
import { InfrastructureCreateResponse } from '@/types/infrastructure';
import { resolveOnboardingScript, getOnboardingMisconfiguration, buildBootstrapEnvExports } from '@/lib/onboarding-scripts';
import {
  isCfnOnboardingEnabled,
  getCfnOnboardingMisconfiguration,
  buildQuickCreateLink,
} from '@/lib/onboarding-cloudformation';
import { API_GATEWAY_URL } from '../_lib/constants';
import { useCopy } from '../_lib/use-copy';
import { useConnectedPoll } from '../_lib/use-connected-poll';
import { useAccountSiblings } from '../_lib/use-account-siblings';
import { ScriptOnboardingPanel } from './script-onboarding-panel';
import { CloudFormationOnboardingPanel } from './cloudformation-onboarding-panel';

export function ConnectAccountView({ createdInfra }: { createdInfra: InfrastructureCreateResponse }) {
  const router = useRouter();
  const { copiedKey, copy } = useCopy();
  const connected = useConnectedPoll(createdInfra.id);

  const bootstrapEnv = buildBootstrapEnvExports(
    createdInfra,
    createdInfra.onboarding_token,
    `${API_GATEWAY_URL}/api/infrastructures/onboarding/callback`,
  );

  const onboardingMisconfig = getOnboardingMisconfiguration();
  let bootstrapScript: ReturnType<typeof resolveOnboardingScript> | null = null;
  if (!onboardingMisconfig) {
    try {
      bootstrapScript = resolveOnboardingScript('bootstrap', bootstrapEnv);
    } catch {
      bootstrapScript = null;
    }
  }

  const cfnUiEnabled = isCfnOnboardingEnabled() && !createdInfra.is_mock;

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
      platformAccountId: createdInfra.platform_account_id,
      platformUser: createdInfra.platform_user,
    })
    : null;

  return (
    <div className="reveal mx-auto w-full max-w-2xl space-y-6">
      <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
        <ArrowLeft className="size-3.5" /> Back
      </button>

      <LaunchSequence current="connect" />

      <PageHeader
        title="Connect your AWS account"
        description={
          cfnUiEnabled ? (
            <>Finish onboarding account <span className="font-mono text-foreground">{createdInfra.code}</span> with the shell script or a CloudFormation stack. Provisioning starts on its own once either one finishes.</>
          ) : (
            <>Run this command in a shell with AWS credentials for account <span className="font-mono text-foreground">{createdInfra.code}</span>. Provisioning starts on its own once the script finishes.</>
          )
        }
      />

      {connected && (
        <div className="flex items-start gap-3 rounded-lg border border-success/30 bg-success/10 p-4">
          <Check className="mt-0.5 size-4 shrink-0 text-success" />
          <div className="flex-1 space-y-1">
            <p className="text-sm font-medium text-foreground">AWS account connected</p>
            <p className="text-xs text-muted-foreground">Provisioning has started. It takes about 5-10 minutes on Fargate and 15-20 on EKS.</p>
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
        <ScriptOnboardingPanel
          createdInfra={createdInfra}
          onboardingMisconfig={onboardingMisconfig}
          bootstrapScript={bootstrapScript}
          copiedKey={copiedKey}
          copy={copy}
        />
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
