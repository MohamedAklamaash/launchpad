'use client';

import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { PendingAction } from '../_lib/types';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  appName: string;
  actionLoading: boolean;
  pendingAction: PendingAction;
  onConfirm: () => void;
}

export function DeleteDialog({ open, onOpenChange, appName, actionLoading, pendingAction, onConfirm }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Delete application</DialogTitle>
          <DialogDescription>
            Delete <span className="text-foreground font-mono">{appName}</span>? This can’t be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant="destructive" disabled={actionLoading}
            onClick={onConfirm}>
            {pendingAction === 'delete' ? 'Deleting…' : 'Delete'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
