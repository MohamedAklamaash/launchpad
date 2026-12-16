import { AlertTriangle, Moon, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ErrorState } from '@/components/ui/notice';
import { Application } from '@/types/application';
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

export function ErrorBanner({
  app,
  canRetry,
  retrying,
  onRetry,
}: {
  app: Application;
  canRetry: boolean;
  retrying: boolean;
  onRetry: () => void;
}) {
  const failedDeploy = app.status === 'FAILED';
  return (
    <ErrorState
      title={failedDeploy ? 'The last deploy failed' : 'Something needs attention'}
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
        canRetry && failedDeploy ? (
          <Button size="sm" onClick={onRetry} disabled={retrying}>
            <RefreshCw className={cn('size-3.5', retrying && 'motion-safe:animate-spin')} /> {retrying ? 'Queuing…' : 'Retry'}
          </Button>
        ) : undefined
      }
    />
  );
}
