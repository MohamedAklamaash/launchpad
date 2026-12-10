'use client';

import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { apiErrorMessage, organizationApi } from '@/lib/api/organizations';

export function RenameDialog({
  open,
  onOpenChange,
  orgId,
  current,
  onRenamed,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgId: string;
  current: string;
  onRenamed: () => Promise<void>;
}) {
  const [name, setName] = useState(current);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) setName(current);
  }, [open, current]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await organizationApi.rename(orgId, name.trim());
      await onRenamed();
      toast.success('Organization renamed');
      onOpenChange(false);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Failed to rename'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !saving && onOpenChange(o)}>
      <DialogContent>
        <form onSubmit={save} className="grid gap-4">
          <DialogHeader>
            <DialogTitle className="font-display text-xl font-semibold">Rename organization</DialogTitle>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="rename-org">Name</Label>
            <Input id="rename-org" value={name} onChange={(e) => setName(e.target.value)} required maxLength={64} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>Cancel</Button>
            <Button type="submit" disabled={saving || !name.trim() || name.trim() === current}>{saving ? 'Saving…' : 'Save'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
