import { healthBadge, type HealthSubject } from '@/lib/app-health';
import { StatusBadge } from '@/components/ui/status-badge';

export function HealthBadge({ app, simulated, className }: { app: HealthSubject; simulated?: boolean; className?: string }) {
  const badge = healthBadge(app, simulated);
  if (!badge) return null;
  return (
    <span title={badge.title} className={className}>
      <StatusBadge status={badge.statusKey} />
    </span>
  );
}
