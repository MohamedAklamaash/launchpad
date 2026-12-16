'use client';

import { AlertTriangle, Check, Clock, Loader2 } from 'lucide-react';
import { CopyButton } from '@/components/landing/copy-button';
import { cn } from '@/lib/utils';

export type CommandStatusState = 'idle' | 'waiting' | 'received' | 'done' | 'failed' | 'timeout';

export interface CommandStatus {
  state: CommandStatusState;
  text: React.ReactNode;
  /** "Usually under a minute" */
  etaText?: string;
  /** Slot for follow-up actions once waiting has gone on too long. */
  actions?: React.ReactNode;
}

const STATUS_STYLE: Record<CommandStatusState, { icon: React.ReactNode; className: string }> = {
  idle: { icon: null, className: 'text-muted-foreground' },
  waiting: { icon: <Loader2 className="size-3.5 motion-safe:animate-spin" aria-hidden="true" />, className: 'text-brand' },
  received: { icon: <Loader2 className="size-3.5 motion-safe:animate-spin" aria-hidden="true" />, className: 'text-brand' },
  done: { icon: <Check className="size-3.5" aria-hidden="true" />, className: 'text-success' },
  failed: { icon: <AlertTriangle className="size-3.5" aria-hidden="true" />, className: 'text-destructive' },
  timeout: { icon: <Clock className="size-3.5" aria-hidden="true" />, className: 'text-warning' },
};

/**
 * A command the customer runs somewhere else: title bar with a copy button, the full command as
 * text (labelled, so the e2e suite and screen readers read it whole), and an optional status strip
 * that tells them what Launchpad is waiting for and what happened.
 */
export function CommandBlock({
  title,
  code,
  label,
  status,
  onCopy,
  className,
}: {
  title: string;
  code: string;
  /** Accessible name of the command text, e.g. "Onboarding command". Defaults to the title. */
  label?: string;
  status?: CommandStatus;
  onCopy?: () => void;
  className?: string;
}) {
  const style = status ? STATUS_STYLE[status.state] : null;
  return (
    <figure className={cn('min-w-0 overflow-hidden rounded-lg border border-border bg-surface-1', className)}>
      <figcaption className="flex items-center justify-between gap-3 border-b border-border px-3 py-2">
        <span className="truncate font-mono text-xs text-muted-foreground">{title}</span>
        <CopyButton text={code} onCopied={onCopy} />
      </figcaption>
      <pre tabIndex={0} aria-label={label ?? title} className="whitespace-pre-wrap break-all px-4 py-3.5 font-mono text-xs leading-[1.6] text-foreground">
        <code>{code}</code>
      </pre>
      {status && style && (
        <div role="status" aria-live="polite" className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-border bg-card px-3 py-2 text-xs">
          <span className={cn('inline-flex items-center gap-1.5 font-medium', style.className)}>
            {style.icon}
            {status.text}
          </span>
          {status.etaText && <span className="text-muted-foreground">{status.etaText}</span>}
          {status.actions && <span className="ml-auto flex items-center gap-2">{status.actions}</span>}
        </div>
      )}
    </figure>
  );
}
