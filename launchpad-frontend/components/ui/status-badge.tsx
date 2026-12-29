import { cn } from '@/lib/utils';

export type Tone = 'success' | 'brand' | 'warning' | 'destructive' | 'muted';

const TONE: Record<string, { tone: Tone; pulse?: boolean; label: string }> = {
  ACTIVE: { tone: 'success', label: 'Active' },
  UPDATING: { tone: 'brand', pulse: true, label: 'Updating' },
  PROVISIONING: { tone: 'brand', pulse: true, label: 'Provisioning' },
  PENDING: { tone: 'warning', pulse: true, label: 'Pending' },
  ERROR: { tone: 'destructive', label: 'Error' },
  DESTROYING: { tone: 'warning', pulse: true, label: 'Destroying' },
  DESTROYED: { tone: 'muted', label: 'Destroyed' },
  CREATED: { tone: 'warning', pulse: true, label: 'Created' },
  BUILDING: { tone: 'brand', pulse: true, label: 'Building' },
  PUSHING_IMAGE: { tone: 'brand', pulse: true, label: 'Pushing image' },
  DEPLOYING: { tone: 'brand', pulse: true, label: 'Deploying' },
  HEALTHY: { tone: 'success', label: 'Healthy' },
  DEGRADED: { tone: 'warning', label: 'Degraded' },
  UNHEALTHY: { tone: 'destructive', label: 'Unhealthy' },
  SLEEPING: { tone: 'muted', label: 'Sleeping' },
  FAILED: { tone: 'destructive', label: 'Failed' },
  DELETING: { tone: 'warning', pulse: true, label: 'Deleting' },
  DELETED: { tone: 'muted', label: 'Deleted' },
};

export const TONE_DOT: Record<Tone, string> = {
  success: 'bg-success',
  brand: 'bg-brand',
  warning: 'bg-warning',
  destructive: 'bg-destructive',
  muted: 'bg-muted-foreground',
};

const TEXT: Record<Tone, string> = {
  success: 'text-success',
  brand: 'text-brand',
  warning: 'text-warning',
  destructive: 'text-destructive',
  muted: 'text-muted-foreground',
};

export function statusTone(status?: string | null): Tone {
  return (status && TONE[status]?.tone) || 'muted';
}

export function StatusBadge({ status, className }: { status?: string | null; className?: string }) {
  if (!status) return null;
  const s = TONE[status] ?? { tone: 'muted' as Tone, label: status };
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-xs font-medium', TEXT[s.tone], className)}>
      <span className={cn('size-1.5 rounded-full', TONE_DOT[s.tone], s.pulse && 'animate-pulse')} />
      {s.label}
    </span>
  );
}

const TONE_RANK: Record<Tone, number> = { destructive: 0, brand: 1, warning: 2, success: 3, muted: 4 };

export const STATUS_RANK: Record<string, number> = Object.fromEntries(
  Object.entries(TONE).map(([status, { tone }]) => [status, TONE_RANK[tone]]),
);
