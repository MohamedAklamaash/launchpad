'use client';

import { useEffect, useState } from 'react';
import { Timer } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { infrastructureOpsApi } from '@/lib/api/infrastructure-ops';
import { MAX_TTL_HOURS, remainingLabel } from '@/lib/ttl';

const TICK_MS = 60_000;

/** Trial mode: when set, Launchpad deletes everything on its own at expires_at unless it is extended. */
export function TtlPanel({
  infraId,
  expiresAt,
  canManage,
  onChanged,
}: {
  infraId: string;
  expiresAt: string | null | undefined;
  canManage: boolean;
  onChanged: () => void;
}) {
  const [now, setNow] = useState(() => Date.now());
  const [hours, setHours] = useState('24');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(t);
  }, []);

  const apply = async (change: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await change();
      toast.success(done);
      onChanged();
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Could not change the timer');
    } finally {
      setBusy(false);
    }
  };

  const parsed = Number(hours);
  const validHours = Number.isInteger(parsed) && parsed >= 1 && parsed <= MAX_TTL_HOURS;

  if (!expiresAt && !canManage) return null;

  return (
    <section aria-label="Automatic deletion" className="rounded-lg border border-border bg-card px-4 py-3">
      {expiresAt ? (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 text-sm">
            <p className="flex items-center gap-2 font-medium text-foreground">
              <Timer className="size-4 text-warning" aria-hidden="true" />
              {remainingLabel(expiresAt, now) ? `Deletes itself in ${remainingLabel(expiresAt, now)}` : 'Deleting itself now'}
            </p>
            <p className="mt-0.5 text-xs text-muted-foreground">
              On {new Date(expiresAt).toLocaleString()}. Everything Launchpad created is removed, as with Delete everything.
            </p>
          </div>
          {canManage && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" disabled={busy} onClick={() => apply(() => infrastructureOpsApi.extendTtl(infraId, 24), 'Extended by 1 day')}>
                Extend by 1 day
              </Button>
              <Button size="sm" variant="outline" disabled={busy} onClick={() => apply(() => infrastructureOpsApi.extendTtl(infraId, 168), 'Extended by 7 days')}>
                Extend by 7 days
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => apply(() => infrastructureOpsApi.setTtl(infraId, null), 'Automatic deletion is off')}>
                Turn off
              </Button>
            </div>
          )}
        </div>
      ) : (
        <form
          className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between"
          onSubmit={(e) => {
            e.preventDefault();
            if (validHours) void apply(() => infrastructureOpsApi.setTtl(infraId, parsed), `Deletes itself in ${parsed} hour${parsed === 1 ? '' : 's'}`);
          }}
        >
          <div className="min-w-0 text-sm">
            <p className="font-medium text-foreground">Delete automatically</p>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Good for a trial: Launchpad deletes everything it created after this many hours, and emails you first.
            </p>
          </div>
          <div className="flex items-end gap-2">
            <div className="space-y-1">
              <Label htmlFor="ttl-hours" className="text-xs text-muted-foreground">Hours (1 to {MAX_TTL_HOURS})</Label>
              <Input
                id="ttl-hours"
                type="number"
                inputMode="numeric"
                min={1}
                max={MAX_TTL_HOURS}
                value={hours}
                onChange={(e) => setHours(e.target.value)}
                aria-invalid={!validHours}
                className="w-24 font-mono"
              />
            </div>
            <Button type="submit" size="sm" disabled={busy || !validHours}>Turn on</Button>
          </div>
        </form>
      )}
    </section>
  );
}
