import { AlertTriangle, CircleAlert, Moon } from 'lucide-react';
import { FailureHintText } from '@/components/failure-hint';
import { Application } from '@/types/application';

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

export function ErrorBanner({ app }: { app: Application }) {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-destructive/30 bg-destructive-soft px-4 py-3">
      <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" />
      <div className="min-w-0 flex-1">
        <p className="mb-1.5 text-sm font-medium text-foreground">{app.status === 'FAILED' ? 'Last deploy failed' : 'Error'}</p>
        {app.failure_hint && <div className="mb-2"><FailureHintText hint={app.failure_hint} /></div>}
        <pre className="data max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-card px-3 py-2 text-muted-foreground">{app.error_message}</pre>
      </div>
    </div>
  );
}
