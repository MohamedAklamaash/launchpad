'use client';

import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { apiErrorMessage, organizationApi } from '@/lib/api/organizations';
import type { OrgMember } from '@/types/organization';

export function TransferDialog({
  open,
  onOpenChange,
  orgId,
  orgName,
  candidates,
  onTransferred,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgId: string;
  orgName: string;
  candidates: OrgMember[];
  onTransferred: () => void;
}) {
  const [targetId, setTargetId] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const target = candidates.find((m) => m.account_id === targetId) ?? null;

  useEffect(() => {
    if (!open) {
      setTargetId('');
      setConfirming(false);
    }
  }, [open]);

  const transfer = async () => {
    if (!target?.account_id) return;
    setBusy(true);
    try {
      await organizationApi.transferOwnership(orgId, target.account_id);
      onOpenChange(false);
      onTransferred();
    } catch (err) {
      const res = (err as { response?: { status?: number; data?: { code?: string } } }).response;
      if (res?.status === 401 && res.data?.code === 'reauth_required') return;
      toast.error(apiErrorMessage(err, 'Failed to transfer ownership'));
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !busy && onOpenChange(o)}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-semibold">Transfer ownership</DialogTitle>
          <DialogDescription>
            {confirming
              ? `Transfer ${orgName} to ${target?.display_name}?`
              : 'Choose the member who becomes the owner.'}
          </DialogDescription>
        </DialogHeader>

        {!confirming ? (
          <>
            {candidates.length === 0 ? (
              <p className="text-sm text-muted-foreground">Invite someone and wait for them to join first.</p>
            ) : (
              <div className="space-y-1.5">
                <Label htmlFor="new-owner">New owner</Label>
                <Select value={targetId} onValueChange={(v) => v && setTargetId(v)}>
                  <SelectTrigger id="new-owner" className="w-full">
                    <SelectValue placeholder="Select a member">
                      {target ? `${target.display_name}${target.email ? ` (${target.email})` : ''}` : undefined}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {candidates.map((m) => (
                      <SelectItem key={m.id} value={m.account_id!} className="text-sm py-2">
                        {m.display_name}{m.email ? ` (${m.email})` : ''}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}
            <DialogFooter>
              <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
              <Button onClick={() => setConfirming(true)} disabled={!target}>Continue</Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground marker:text-faint">
              <li>{target?.display_name} becomes the owner, with sole control of nuke, exit and billing.</li>
              <li>You become an admin and are signed out everywhere.</li>
              <li>You will be asked to sign in again to confirm if your login is not recent.</li>
            </ul>
            <DialogFooter>
              <Button variant="outline" onClick={() => setConfirming(false)} disabled={busy}>Back</Button>
              <Button variant="destructive" onClick={transfer} disabled={busy}>{busy ? 'Transferring…' : 'Transfer ownership'}</Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
