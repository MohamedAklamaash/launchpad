import { AlertTriangle, CircleAlert, CircleCheck, Info } from 'lucide-react';
import Link from 'next/link';
import { buttonVariants } from '@/components/ui/button-variants';
import { CommandBlock } from '@/components/ui/command-block';
import type { FixCard } from '@/lib/failure-fix';
import { cn } from '@/lib/utils';

export type NoticeTone = 'info' | 'success' | 'warning' | 'destructive';

const TONE: Record<NoticeTone, { icon: typeof Info; box: string; icon_: string }> = {
  info: { icon: Info, box: 'border-brand/30 bg-brand-soft', icon_: 'text-brand' },
  success: { icon: CircleCheck, box: 'border-success/30 bg-success-soft', icon_: 'text-success' },
  warning: { icon: AlertTriangle, box: 'border-warning/40 bg-warning-soft', icon_: 'text-warning' },
  destructive: { icon: CircleAlert, box: 'border-destructive/30 bg-destructive-soft', icon_: 'text-destructive' },
};

/** Inline message with one tone, a title, a sentence or two, and at most one action. */
export function Notice({
  tone = 'info',
  title,
  children,
  action,
  className,
}: {
  tone?: NoticeTone;
  title?: string;
  children?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  const t = TONE[tone];
  const Icon = t.icon;
  return (
    <div role={tone === 'destructive' ? 'alert' : 'status'} className={cn('flex gap-3 rounded-lg border px-4 py-3 text-sm', t.box, className)}>
      <Icon className={cn('mt-0.5 size-4 shrink-0', t.icon_)} aria-hidden="true" />
      <div className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
        <div className="min-w-0 flex-1 space-y-1">
          {title && <p className="font-medium text-foreground">{title}</p>}
          {children && <div className="text-muted-foreground">{children}</div>}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    </div>
  );
}

/**
 * An error that is never a dead end: what happened, why (reason), the next click (nextStep), and
 * the raw detail folded away for whoever needs it. `code` lands on data-failure-code for tests.
 */
export function ErrorState({
  title,
  reason,
  nextStep,
  code,
  details,
  action,
  fix,
  className,
}: {
  title: string;
  reason?: React.ReactNode;
  nextStep?: React.ReactNode;
  code?: string;
  details?: string;
  action?: React.ReactNode;
  /** The cause and numbered fix; shown in full, ahead of the folded raw error. */
  fix?: FixCard;
  className?: string;
}) {
  return (
    <div role="alert" data-failure-code={code} className={cn('rounded-lg border border-destructive/30 bg-destructive-soft px-4 py-3.5 text-sm', className)}>
      <div className="flex gap-3">
        <CircleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
        <div className="min-w-0 flex-1 space-y-1.5">
          <p className="font-medium text-foreground">{title}</p>
          {reason && <p className="text-foreground/90">{reason}</p>}
          {fix && <FixSteps fix={fix} />}
          {!fix && nextStep && (
            <p className="text-muted-foreground">
              <span className="font-medium text-foreground">Next step: </span>
              {nextStep}
            </p>
          )}
          {action && <div className="pt-1">{action}</div>}
          {details && (
            <details className="smooth pt-1">
              <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">Show the raw error</summary>
              <pre aria-label="Raw error" tabIndex={0} className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border bg-card p-3 font-mono text-xs text-foreground">
                {details}
              </pre>
            </details>
          )}
        </div>
      </div>
    </div>
  );
}

function FixSteps({ fix }: { fix: FixCard }) {
  return (
    <div className="space-y-2 pt-1" data-testid="fix-card">
      <p className="font-medium text-foreground">How to fix</p>
      <ol className="list-decimal space-y-1 pl-5 text-foreground/90 marker:text-muted-foreground">
        {fix.steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      {fix.snippet && <CommandBlock title={fix.snippet.title} code={fix.snippet.code} />}
      {fix.action && (
        <Link href={fix.action.href} scroll={false} className={buttonVariants({ size: 'sm', variant: 'outline' })}>
          {fix.action.label}
        </Link>
      )}
      {fix.reportHref && (
        <a href={fix.reportHref} target="_blank" rel="noreferrer" className="inline-block text-xs text-brand underline-offset-4 hover:underline">
          Report this
        </a>
      )}
    </div>
  );
}
