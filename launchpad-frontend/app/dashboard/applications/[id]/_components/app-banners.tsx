'use client';

import { useState } from 'react';
import Link from 'next/link';
import { AlertTriangle, GitPullRequest, Moon, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ErrorState } from '@/components/ui/notice';
import { FixPullRequestAction } from '@/components/fix-pull-request/fix-pull-request-action';
import { fixCard } from '@/lib/failure-fix';
import { Application, PrPreview } from '@/types/application';
import { previewExpiryText, pullRequestLabel } from '@/lib/pr-previews';
import { remainingLabel } from '@/lib/ttl';
import { cn } from '@/lib/utils';

export function ExitedBanner() {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-warning/30 bg-warning-soft px-4 py-3">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" />
      <div>
        <p className="text-sm font-medium text-foreground">Infrastructure exited</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          This application&apos;s infrastructure has completed the exit flow. Deploys, rollbacks,
          config changes and auto-deploy on push are disabled. Runtime logs still work.
        </p>
      </div>
    </div>
  );
}

export function SleepingBanner() {
  return (
    <div className="flex items-center gap-3 rounded-lg border border-border bg-surface-1 px-4 py-3">
      <Moon className="size-3.5 shrink-0 text-muted-foreground" />
      <p className="text-sm text-foreground">Scaled to zero. Use Wake up to bring it back.</p>
    </div>
  );
}

export function PreviewBanner({ preview }: { preview: PrPreview }) {
  const [now] = useState(() => Date.now());
  return (
    <div className="flex items-start gap-3 rounded-lg border border-border bg-surface-1 px-4 py-3">
      <GitPullRequest className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <div className="min-w-0 text-sm text-foreground">
        <p>
          Preview of pull request{' '}
          <a href={preview.pr_url} target="_blank" rel="noreferrer" className="font-medium hover:underline">
            {pullRequestLabel(preview.pr_number, preview.pr_title)}
          </a>
          . It is rebuilt on every push to that branch.
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {previewExpiryText(remainingLabel(preview.expires_at, now))}.{' '}
          <Link href={`/dashboard/applications/${preview.parent_id}`} className="text-brand hover:underline">
            Back to the application
          </Link>
        </p>
      </div>
    </div>
  );
}

export function ErrorBanner({
  app,
  canRetry,
  retrying,
  onRetry,
  onEdit,
}: {
  app: Application;
  canRetry: boolean;
  retrying: boolean;
  onRetry: () => void;
  onEdit?: () => void;
}) {
  const failedDeploy = app.status === 'FAILED';
  const title = failedDeploy ? 'The last deploy failed' : 'Something needs attention';
  return (
    <ErrorState
      title={title}
      fix={app.failure_hint ? fixCard(app.failure_hint, title) : undefined}
      reason={app.failure_hint?.reason ?? (failedDeploy ? 'The build or the rollout stopped before the new version was serving traffic. The previous version, if any, is still running.' : undefined)}
      nextStep={
        app.failure_hint?.next_step ??
        (failedDeploy
          ? 'Open the build log of the failed deploy in the history below to see the last lines, fix the cause in your repository and push again, or retry the same commit.'
          : undefined)
      }
      code={app.failure_hint?.code}
      details={app.error_message ?? undefined}
      action={
        failedDeploy && (canRetry || onEdit) ? (
          <div className="flex flex-wrap items-center gap-2">
            {canRetry && (
              <Button size="sm" onClick={onRetry} disabled={retrying}>
                <RefreshCw className={cn('size-3.5', retrying && 'motion-safe:animate-spin')} /> {retrying ? 'Queuing…' : 'Retry'}
              </Button>
            )}
            {onEdit && <Button size="sm" variant="outline" onClick={onEdit}>Edit settings</Button>}
            <FixPullRequestAction
              source={{ kind: 'application', applicationId: app.id }}
              code={app.failure_hint?.code}
              failed
              allowed={canRetry}
            />
          </div>
        ) : undefined
      }
    />
  );
}
