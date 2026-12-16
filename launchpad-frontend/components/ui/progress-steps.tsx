'use client';

import { useEffect, useState } from 'react';
import { StatusTimeline, type TimelineStep } from '@/components/ui/status-timeline';
import { cn } from '@/lib/utils';

function elapsedLabel(startedAt: string, now: number): string | null {
  const start = Date.parse(startedAt);
  if (!Number.isFinite(start)) return null;
  const mins = Math.max(0, Math.round((now - start) / 60000));
  if (mins < 1) return 'Started under a minute ago';
  return `${mins} min elapsed`;
}

/**
 * StatusTimeline plus the two things people actually want to know about a long operation: how
 * long it has been running and how long it usually takes. `etaMinutes` is the registry string
 * ("5 to 10"). The elapsed line updates every 30 seconds and is a live region.
 */
export function ProgressSteps({
  steps,
  label,
  startedAt,
  etaMinutes,
  note,
  className,
}: {
  steps: TimelineStep[];
  label: string;
  startedAt?: string | null;
  etaMinutes?: string | null;
  note?: React.ReactNode;
  className?: string;
}) {
  const [now, setNow] = useState(() => Date.now());
  const running = steps.some((s) => s.state === 'current');
  useEffect(() => {
    if (!running || !startedAt) return;
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, [running, startedAt]);

  const elapsed = running && startedAt ? elapsedLabel(startedAt, now) : null;
  const eta = running && etaMinutes ? `usually ${etaMinutes} minutes` : null;

  return (
    <div className={cn('space-y-2', className)}>
      <StatusTimeline steps={steps} label={label} />
      {(elapsed || eta || note) && (
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-1 text-xs text-muted-foreground">
          {(elapsed || eta) && (
            <p role="status" className="tabular">
              {[elapsed, eta].filter(Boolean).join(' · ')}
            </p>
          )}
          {note && <p>{note}</p>}
        </div>
      )}
    </div>
  );
}
