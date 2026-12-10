import { cn } from '@/lib/utils';

export function SettingsGroup({ title, tone, children }: { title: string; tone?: 'danger'; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className={cn('px-1 text-xs font-medium', tone === 'danger' ? 'text-destructive' : 'text-muted-foreground')}>{title}</h3>
      {children}
    </section>
  );
}

export function SettingsRow({ title, description, action, tone, highlight }: { title: string; description: React.ReactNode; action: React.ReactNode; tone?: 'danger'; highlight?: boolean }) {
  return (
    <div
      className={cn(
        'flex items-center justify-between gap-4 rounded-lg border px-4 py-3',
        tone === 'danger' ? 'border-destructive/30' : 'border-border bg-surface-1',
        highlight && 'border-warning/50',
      )}
    >
      <div className="min-w-0">
        <p className="text-sm font-medium text-foreground">{title}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>
      </div>
      <div className="shrink-0">{action}</div>
    </div>
  );
}
