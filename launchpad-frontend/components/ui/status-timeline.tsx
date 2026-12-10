import { Check, X } from 'lucide-react';
import { cn } from '@/lib/utils';

export type StepState = 'done' | 'current' | 'pending' | 'error';

export interface TimelineStep {
  label: string;
  state: StepState;
  detail?: React.ReactNode;
}

const STATE_TEXT: Record<StepState, string> = {
  done: 'complete',
  current: 'in progress',
  pending: 'not started',
  error: 'failed',
};

function Marker({ state }: { state: StepState }) {
  if (state === 'done') {
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-success/15 text-success">
        <Check className="size-3" strokeWidth={3} aria-hidden="true" />
      </span>
    );
  }
  if (state === 'error') {
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-destructive/15 text-destructive">
        <X className="size-3" strokeWidth={3} aria-hidden="true" />
      </span>
    );
  }
  if (state === 'current') {
    return (
      <span className="relative flex size-5 items-center justify-center rounded-full border border-brand/50 bg-brand-soft">
        <span className="size-2 rounded-full bg-brand motion-safe:animate-pulse" />
      </span>
    );
  }
  return <span className="flex size-5 items-center justify-center rounded-full border border-hairline-strong bg-card" />;
}

export function StatusTimeline({ steps, label, className }: { steps: TimelineStep[]; label: string; className?: string }) {
  const current = steps.find((s) => s.state === 'current' || s.state === 'error');
  return (
    <div className={cn('rounded-lg border border-border bg-card px-4 py-3.5', className)}>
      <ol aria-label={label} className="grid gap-3 sm:flex sm:items-start sm:gap-0">
        {steps.map((step, i) => (
          <li key={step.label} className="flex items-center gap-2.5 sm:flex-1 sm:flex-col sm:items-start sm:gap-2">
            <div className="flex items-center sm:w-full">
              <Marker state={step.state} />
              {i < steps.length - 1 && (
                <span
                  aria-hidden="true"
                  className={cn('mx-2 hidden h-px flex-1 sm:block', step.state === 'done' ? 'bg-success/40' : 'bg-border')}
                />
              )}
            </div>
            <span
              className={cn(
                'text-xs',
                step.state === 'pending' ? 'text-muted-foreground' : 'font-medium text-foreground',
                step.state === 'error' && 'text-destructive',
              )}
            >
              {step.label}
              <span className="sr-only">, {STATE_TEXT[step.state]}</span>
            </span>
          </li>
        ))}
      </ol>
      {current?.detail && (
        <p role="status" className="mt-3 border-t border-border pt-3 text-xs text-muted-foreground">
          {current.detail}
        </p>
      )}
    </div>
  );
}
