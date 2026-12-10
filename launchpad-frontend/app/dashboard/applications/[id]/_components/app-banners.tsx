import { AlertTriangle, Moon } from 'lucide-react';
import { Application } from '@/types/application';
import { IN_FLIGHT_HINT } from '../_lib/constants';

export function ExitedBanner() {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-warning/30 bg-warning/10 px-4 py-3">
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

export function InFlightBanner({ status }: { status: string }) {
  return (
    <div role="status" className="flex items-center gap-3 rounded-lg border border-border bg-surface-1 px-4 py-3">
      <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-brand" />
      <p className="text-sm text-foreground">{IN_FLIGHT_HINT[status]}</p>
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
    <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3">
      <p className="mb-1 text-sm font-medium text-foreground">{app.status === 'FAILED' ? 'Last deploy failed' : 'Error'}</p>
      <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-xs text-muted-foreground">{app.error_message}</pre>
    </div>
  );
}
