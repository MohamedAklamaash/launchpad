'use client';

import { Copy, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { SourceMark } from '@/components/source-mark';
import { DEFAULT_SOURCE_PROVIDER, sourceLabel } from '@/lib/source-providers';
import { useSourceProviders } from '@/lib/use-source-providers';
import { Application } from '@/types/application';
import { FOCUS_ICON } from '../_lib/constants';
import { WebhookCredentials } from '../_lib/types';
import { webhookStatusText } from '../_lib/webhook-status';

interface Props {
  app: Application;
  canEdit: boolean;
  webhookCreds: WebhookCredentials | null;
  webhookLoading: boolean;
  onGenerate: () => void;
  onCopy: (value: string, label: string) => void;
}

export function WebhookSection({ app, canEdit, webhookCreds, webhookLoading, onGenerate, onCopy }: Props) {
  const providers = useSourceProviders();
  const providerId = app.source_provider || DEFAULT_SOURCE_PROVIDER;
  return (
    <section id="auto-deploy" className="scroll-mt-20 rounded-lg border border-border bg-card p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="flex min-w-0 items-start gap-3">
          <span className="mt-0.5"><SourceMark id={providerId} size={16} /></span>
          <div className="min-w-0">
            <h2 className="text-sm font-medium text-foreground">Auto-deploy on push</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Redeploy on every push to{' '}
              <span className="data">{app.branch}</span>.
            </p>
            <p className="mt-1.5 text-xs text-muted-foreground" data-testid="webhook-status">
              {webhookStatusText(app, sourceLabel(providers, providerId))}
            </p>
            {app.webhook_hint && (
              <div className="mt-2 text-xs text-foreground" data-testid="webhook-fix">
                <p>{app.webhook_hint.reason}</p>
                <ol className="mt-1 list-decimal space-y-0.5 pl-5 text-muted-foreground">
                  {(app.webhook_hint.steps ?? [app.webhook_hint.next_step]).map((step) => <li key={step}>{step}</li>)}
                </ol>
              </div>
            )}
          </div>
        </div>
        {canEdit && (
          <Button onClick={onGenerate} disabled={webhookLoading} variant="outline" size="sm" className="shrink-0 self-start">
            <RefreshCw className={cn('size-3', webhookLoading && 'animate-spin')} />
            {webhookCreds || app.webhook_configured ? 'Rotate secret' : 'Generate webhook secret'}
          </Button>
        )}
      </div>
      {webhookCreds?.registered && (
        <p className="mt-4 rounded-md border border-border bg-surface-1 px-3 py-2 text-xs text-foreground" role="status">
          Launchpad registered the webhook on {sourceLabel(providers, providerId)} for you. Nothing to copy or paste.
        </p>
      )}
      {webhookCreds && !webhookCreds.registered && (
        <div className="mt-4 space-y-3">
          <div className="rounded-md border border-warning/30 bg-warning-soft px-3 py-2">
            <p className="text-xs text-foreground">This secret is shown once. Copy it now and store it somewhere safe.</p>
          </div>
          <div className="space-y-2.5">
            <div>
              <p className="mb-1.5 text-xs font-medium text-foreground/90">Webhook URL</p>
              <div className="flex items-center gap-2">
                <code className="flex-1 data break-all rounded-md border border-border bg-surface-1 px-2.5 py-1.5">
                  {webhookCreds.webhook_url}
                </code>
                <button
                  type="button"
                  onClick={() => onCopy(webhookCreds.webhook_url, 'URL')}
                  className={cn('rounded-md p-2', FOCUS_ICON)}
                  aria-label="Copy webhook URL"
                >
                  <Copy className="size-3.5" />
                </button>
              </div>
            </div>
            <div>
              <p className="mb-1.5 text-xs font-medium text-foreground/90">Secret</p>
              <div className="flex items-center gap-2">
                <code className="flex-1 data break-all rounded-md border border-border bg-surface-1 px-2.5 py-1.5">
                  {webhookCreds.secret}
                </code>
                <button
                  type="button"
                  onClick={() => onCopy(webhookCreds.secret, 'Secret')}
                  className={cn('rounded-md p-2', FOCUS_ICON)}
                  aria-label="Copy webhook secret"
                >
                  <Copy className="size-3.5" />
                </button>
              </div>
            </div>
            <p className="text-xs leading-relaxed text-muted-foreground">{webhookCreds.instructions}</p>
          </div>
        </div>
      )}
    </section>
  );
}
