import { ShieldAlert, CloudCog, ExternalLink, Loader2, Copy, Check } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { AwsComputeType, InfrastructureCreateResponse } from '@/types/infrastructure';
import {
  buildStackInfoUrl,
  resolveCfnTemplateUrl,
  CFN_ROLE_NAME,
  QuickCreateLink,
} from '@/lib/onboarding-cloudformation';

export function CloudFormationOnboardingPanel({
  createdInfra, accountState, siblingsLoading, siblingsError, onRetry, misconfig,
  quickCreate, recommendedComputeType, mergedExternalIds, cfnStackName, copiedKey, copy,
}: {
  createdInfra: InfrastructureCreateResponse;
  accountState: 'fresh' | 'cfn_sibling' | 'script_sibling';
  siblingsLoading: boolean;
  siblingsError: boolean;
  onRetry: () => void;
  misconfig: string | null;
  quickCreate: QuickCreateLink | null;
  recommendedComputeType: AwsComputeType;
  mergedExternalIds: string[];
  cfnStackName: string | null;
  copiedKey: string | null;
  copy: (text: string, key: string) => void;
}) {
  if (siblingsLoading) {
    return (
      <div className="flex items-center justify-center gap-2.5 py-6 text-muted-foreground" role="status">
        <Loader2 className="size-4 animate-spin" />
        <p className="text-xs">Checking your AWS account&apos;s onboarding status…</p>
      </div>
    );
  }

  if (siblingsError) {
    return (
      <div className="space-y-2.5 rounded-lg border border-destructive/30 bg-destructive/10 p-4">
        <p className="text-xs text-destructive">Couldn&apos;t check this AWS account&apos;s onboarding status.</p>
        <Button variant="outline" size="sm" onClick={onRetry} className="gap-1.5">
          <Loader2 className="size-3.5" /> Retry
        </Button>
      </div>
    );
  }

  if (accountState === 'script_sibling') {
    return (
      <p className="text-xs text-muted-foreground">
        This AWS account already uses the shell-script onboarding method. An account picks one method for life.
        Use the Script tab instead.
      </p>
    );
  }

  const templateUrl = resolveCfnTemplateUrl(recommendedComputeType);
  const templateLabel = recommendedComputeType === 'eks' ? 'Kubernetes (ecs_fargate + eks)' : 'ECS Fargate';

  const paramRows: { k: string; v: string; key: string }[] = [
    { k: 'ExternalIds', v: mergedExternalIds.join(','), key: 'cfn-external-ids' },
    { k: 'LaunchpadPlatformAccountId', v: createdInfra.platform_account_id ?? '', key: 'cfn-platform-account' },
    { k: 'LaunchpadPlatformUser', v: createdInfra.platform_user ?? '', key: 'cfn-platform-user' },
  ];

  return (
    <div className="space-y-4">
      {misconfig ? (
        <div className="flex items-start gap-3 rounded-lg border border-warning/30 bg-warning/10 p-4">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" />
          <div className="space-y-1">
            <p className="text-sm font-medium text-warning">CloudFormation onboarding is misconfigured</p>
            <p className="text-xs text-warning/80">{misconfig}</p>
          </div>
        </div>
      ) : accountState === 'cfn_sibling' ? (
        <div className="space-y-3">
          <div className="flex items-start gap-3 rounded-lg border border-border bg-surface-1 p-4">
            <CloudCog className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <p className="text-xs text-muted-foreground">
              AWS account <span className="font-mono">{createdInfra.code}</span> already has a CloudFormation-managed
              {' '}<span className="font-mono">{CFN_ROLE_NAME}</span> stack. Update it in place instead of creating a new one:
              open the stack&apos;s <span className="font-medium">Update stack</span> flow, choose
              {' '}<span className="font-medium">Replace current template</span>, and paste the values below.
            </p>
          </div>
          <div className="space-y-2.5 rounded-lg border border-border bg-card p-4">
            <div className="flex items-center gap-2">
              <span className="w-44 shrink-0 text-xs text-muted-foreground">Template (recommended)</span>
              <span className="text-xs text-foreground">{templateLabel}</span>
            </div>
            {templateUrl && (
              <div className="flex items-center gap-2">
                <span className="w-44 shrink-0 text-xs text-muted-foreground">Template URL</span>
                <code className="text-xs font-mono text-foreground break-all flex-1">{templateUrl}</code>
                <button type="button" aria-label="Copy template URL" onClick={() => copy(templateUrl, 'cfn-template-url')} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                  {copiedKey === 'cfn-template-url' ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
                </button>
              </div>
            )}
            {paramRows.map((row) => (
              <div key={row.key} className="flex items-center gap-2">
                <span className="w-44 shrink-0 text-xs text-muted-foreground">{row.k}</span>
                <code className="text-xs font-mono text-foreground break-all flex-1">{row.v}</code>
                <button type="button" aria-label={`Copy ${row.k}`} onClick={() => copy(row.v, row.key)} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                  {copiedKey === row.key ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
                </button>
              </div>
            ))}
          </div>
          {cfnStackName ? (
            <a href={buildStackInfoUrl(cfnStackName)} target="_blank" rel="noopener noreferrer">
              <Button variant="outline" className="w-full gap-1.5">
                <ExternalLink className="size-3.5" /> Open stack in AWS console
              </Button>
            </a>
          ) : (
            <p className="text-xs text-muted-foreground">
              Open CloudFormation in the AWS console (region us-east-1) and find the stack backing{' '}
              <span className="font-mono">{CFN_ROLE_NAME}</span> to apply this update.
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            Once the update completes, click <span className="font-medium">Verify connection</span> on this
            infrastructure&apos;s detail page to finish onboarding.
          </p>
        </div>
      ) : quickCreate ? (
        <div className="space-y-3">
          <div className="space-y-2 rounded-lg border border-border bg-card p-4">
            <div className="flex items-start gap-3">
              <CloudCog className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              <div className="space-y-0.5 flex-1 min-w-0">
                <p className="text-sm font-medium text-foreground">Launch stack ({templateLabel})</p>
                <p className="text-xs text-muted-foreground">
                  Opens the CloudFormation console pre-filled with this infrastructure&apos;s parameters. Review
                  and create the stack there, nothing happens on Launchpad&apos;s side until you verify the
                  connection.
                </p>
              </div>
            </div>
          </div>
          <a href={quickCreate.url} target="_blank" rel="noopener noreferrer">
            <Button className="w-full gap-1.5">
              <ExternalLink className="size-3.5" /> Launch stack in AWS console
            </Button>
          </a>
          <p className="text-xs text-muted-foreground">
            After the stack reaches <span className="font-mono">CREATE_COMPLETE</span>, click{' '}
            <span className="font-medium">Verify connection</span> on this infrastructure&apos;s detail page to
            finish onboarding.
          </p>
        </div>
      ) : (
        <div className="space-y-2.5 rounded-lg border border-border bg-card p-4">
          <p className="text-xs text-muted-foreground">
            The parameter list is too large for a quick-create link, specify the template manually in the AWS
            console and paste these parameters:
          </p>
          {templateUrl && (
            <div className="flex items-center gap-2">
              <span className="w-44 shrink-0 text-xs text-muted-foreground">Template URL</span>
              <code className="text-xs font-mono text-foreground break-all flex-1">{templateUrl}</code>
              <button type="button" aria-label="Copy template URL" onClick={() => copy(templateUrl, 'cfn-template-url')} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                {copiedKey === 'cfn-template-url' ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
              </button>
            </div>
          )}
          {paramRows.map((row) => (
            <div key={row.key} className="flex items-center gap-2">
              <span className="w-44 shrink-0 text-xs text-muted-foreground">{row.k}</span>
              <code className="text-xs font-mono text-foreground break-all flex-1">{row.v}</code>
              <button type="button" aria-label={`Copy ${row.k}`} onClick={() => copy(row.v, row.key)} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                {copiedKey === row.key ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
