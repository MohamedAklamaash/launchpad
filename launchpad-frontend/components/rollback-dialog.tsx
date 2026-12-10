'use client';

import { useEffect, useState } from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { History, Plus, Minus, ShieldAlert } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { Deployment, RollbackPreview } from '@/types/application';
import { toast } from 'sonner';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  appId: string;
  deployment: Deployment | null;
  onRolledBack: () => void;
}

export function RollbackDialog({ open, onOpenChange, appId, deployment, onRolledBack }: Props) {
  const [preview, setPreview] = useState<RollbackPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    if (!open || !deployment) {
      setPreview(null);
      return;
    }
    setLoading(true);
    applicationApi
      .getRollbackPreview(appId, deployment.id)
      .then(setPreview)
      .catch((e: unknown) => {
        const error = e as { response?: { data?: { error?: string } } };
        toast.error(error.response?.data?.error || 'Failed to load rollback preview');
        onOpenChange(false);
      })
      .finally(() => setLoading(false));
  }, [open, deployment, appId, onOpenChange]);

  const confirm = async () => {
    if (!deployment) return;
    setConfirming(true);
    try {
      await applicationApi.rollback(appId, deployment.id);
      toast.success('Rollback queued, auto-deploy is paused until you resume it');
      onOpenChange(false);
      onRolledBack();
    } catch (e: unknown) {
      const error = e as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Failed to queue rollback');
    } finally {
      setConfirming(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <History className="size-4 text-muted-foreground" /> Roll back deployment
          </DialogTitle>
        </DialogHeader>

        {loading || !preview ? (
          <div role="status" aria-busy="true" aria-label="Loading rollback preview" className="h-32 animate-pulse rounded-md border border-border bg-surface-1" />
        ) : (
          <div className="space-y-4">
            <dl className="divide-y divide-border rounded-md border border-border bg-surface-1 px-4">
              <div className="flex items-baseline justify-between gap-4 py-2.5">
                <dt className="text-xs text-muted-foreground">Image</dt>
                <dd><code className="data break-all text-right">{preview.image_tag}</code></dd>
              </div>
              <div className="flex items-baseline justify-between gap-4 py-2.5">
                <dt className="text-xs text-muted-foreground">Resources</dt>
                <dd className="data">
                  {preview.cpu} vCPU · {preview.memory} GB · port {preview.port}
                </dd>
              </div>
              <div className="flex items-baseline justify-between gap-4 py-2.5">
                <dt className="text-xs text-muted-foreground">Deployed</dt>
                <dd className="data">
                  {new Date(preview.deployed_at).toLocaleString()}
                </dd>
              </div>
            </dl>

            {(preview.added_keys.length > 0 || preview.removed_keys.length > 0 || preview.values_changed) ? (
              <div className="rounded-md border border-warning/30 bg-warning-soft p-4 space-y-2">
                <div className="flex items-start gap-2">
                  <ShieldAlert className="size-4 text-warning shrink-0 mt-0.5" />
                  <p className="text-xs font-medium text-foreground">Environment config has changed since this deploy</p>
                </div>
                <p className="text-xs text-muted-foreground">
                  Rolling back restores the image and resources above. Environment variable values are always
                  read fresh from the app&apos;s current config, a rollback never restores an old secret.
                </p>
                <div className="space-y-1 pt-1">
                  {preview.added_keys.map((k) => (
                    <div key={`add-${k}`} className="flex items-center gap-1.5 text-xs font-mono">
                      <Plus className="size-3 text-success shrink-0" />
                      <span className="text-foreground">{k}</span>
                      <span className="text-muted-foreground">(not present at that deploy)</span>
                    </div>
                  ))}
                  {preview.removed_keys.map((k) => (
                    <div key={`rm-${k}`} className="flex items-center gap-1.5 text-xs font-mono">
                      <Minus className="size-3 text-destructive shrink-0" />
                      <span className="text-foreground">{k}</span>
                      <span className="text-muted-foreground">(present at that deploy, missing now)</span>
                    </div>
                  ))}
                  {preview.values_changed && preview.added_keys.length === 0 && preview.removed_keys.length === 0 && (
                    <p className="text-xs text-muted-foreground">One or more shared keys have a different value now.</p>
                  )}
                </div>
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">Environment config is unchanged since this deploy.</p>
            )}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={confirm} disabled={confirming || loading || !preview}>
            {confirming ? 'Queuing…' : 'Confirm rollback'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
