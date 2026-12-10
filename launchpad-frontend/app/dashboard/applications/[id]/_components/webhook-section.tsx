'use client';

import { Copy, Github, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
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
  return (
    <section className="rounded-lg border border-border bg-card p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="flex min-w-0 items-start gap-3">
          <Github className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <div className="min-w-0">
            <h2 className="text-sm font-medium text-foreground">Auto-deploy on push</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Redeploy on every push to{' '}
              <span className="font-mono text-foreground">{app.branch}</span>.
            </p>
            <p className="mt-1 text-xs text-muted-foreground" data-testid="webhook-status">
              {webhookStatusText(app)}
            </p>
          </div>
        </div>
        {canEdit && (
          <Button onClick={onGenerate} disabled={webhookLoading} variant="outline" size="sm" className="shrink-0 self-start">
            <RefreshCw className={cn('size-3', webhookLoading && 'animate-spin')} />
            {webhookCreds || app.webhook_configured ? 'Rotate secret' : 'Generate webhook secret'}
          </Button>
        )}
      </div>
      {webhookCreds && (
        <div className="mt-4 space-y-3">
          <div className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2">
            <p className="text-xs text-foreground">This secret is shown once. Copy it now and store it somewhere safe.</p>
          </div>
          <div className="space-y-2.5">
            <div>
              <p className="mb-1.5 text-xs font-medium text-foreground/90">Webhook URL</p>
              <div className="flex items-center gap-2">
                <code className="flex-1 break-all rounded-md border border-border bg-surface-1 px-2.5 py-1.5 font-mono text-xs text-foreground">
                  {webhookCreds.webhook_url}
                </code>
                <button
                  type="button"
                  onClick={() => onCopy(webhookCreds.webhook_url, 'URL')}
                  className={cn('p-1.5', FOCUS_ICON)}
                  aria-label="Copy webhook URL"
                >
                  <Copy className="size-3.5" />
                </button>
              </div>
            </div>
            <div>
              <p className="mb-1.5 text-xs font-medium text-foreground/90">Secret</p>
              <div className="flex items-center gap-2">
                <code className="flex-1 break-all rounded-md border border-border bg-surface-1 px-2.5 py-1.5 font-mono text-xs text-foreground">
                  {webhookCreds.secret}
                </code>
                <button
                  type="button"
                  onClick={() => onCopy(webhookCreds.secret, 'Secret')}
                  className={cn('p-1.5', FOCUS_ICON)}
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
