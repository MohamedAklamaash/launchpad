import { cn } from '@/lib/utils';

export function Banner({ tone = 'info', children }: { tone?: 'info' | 'error' | 'warning'; children: React.ReactNode }) {
  return (
    <div
      className={cn(
        'rounded-lg border px-4 py-3 text-sm',
        tone === 'info' && 'border-border bg-surface-1 text-foreground',
        tone === 'warning' && 'border-warning/30 bg-warning/10 text-foreground',
        tone === 'error' && 'border-destructive/30 bg-destructive/10 text-foreground',
      )}
    >
      {children}
    </div>
  );
}

export function Dot({ tone, pulse }: { tone: 'brand' | 'warning'; pulse?: boolean }) {
  return <span className={cn('mt-1.5 size-1.5 shrink-0 rounded-full', tone === 'brand' ? 'bg-brand' : 'bg-warning', pulse && 'animate-pulse')} />;
}
