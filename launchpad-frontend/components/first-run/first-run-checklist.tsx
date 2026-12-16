'use client';

import Link from 'next/link';
import { ArrowRight, X } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button-variants';
import { StatusTimeline } from '@/components/ui/status-timeline';
import { cn } from '@/lib/utils';
import type { FirstRunStep } from '@/lib/first-run';

const TONE_BAR: Record<FirstRunStep['tone'], string> = {
  brand: 'bg-brand',
  warning: 'bg-warning',
  destructive: 'bg-destructive',
  success: 'bg-success',
};

/**
 * The one thing to do next on the way to a live application, with the whole journey above it.
 * Rendered first on the overview while `firstRunStep()` has something to say.
 */
export function FirstRunChecklist({ step, onDismiss }: { step: FirstRunStep; onDismiss?: () => void }) {
  const total = step.stages.length;
  const number = Math.min(step.stage + 1, total);
  return (
    <section aria-labelledby="first-run-title" className="relative overflow-hidden rounded-lg border border-border bg-card shadow-card">
      <span aria-hidden="true" className={cn('absolute inset-y-0 left-0 w-0.5', TONE_BAR[step.tone])} />
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <p className="font-mono text-2xs text-muted-foreground">
          Getting started · step {number} of {total}
        </p>
        {step.key === 'live' && onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            className="inline-flex items-center gap-1 rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            <X className="size-3.5" aria-hidden="true" /> Done, hide this
          </button>
        )}
      </div>
      <div className="px-4 pt-4">
        <StatusTimeline steps={step.stages} label="Setup progress" className="border-0 bg-transparent px-0 py-0" />
      </div>
      <div className="flex flex-col gap-4 px-4 pb-4 pt-5 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0 max-w-prose space-y-1">
          <h2 id="first-run-title" className="text-lg font-semibold text-foreground">{step.title}</h2>
          <p className="text-sm text-muted-foreground">{step.body}</p>
          {step.etaText && <p className="text-xs text-muted-foreground tabular">{step.etaText}</p>}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {step.also?.map((a) => (
            <Link key={a.href} href={a.href} className={buttonVariants({ variant: 'outline' })}>
              {a.label}
            </Link>
          ))}
          <Link href={step.href} className={buttonVariants()}>
            {step.cta}
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        </div>
      </div>
    </section>
  );
}
