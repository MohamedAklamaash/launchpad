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
            Delete <span className="text-foreground font-mono">{appName}</span>? This cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          <li>The running service, its URL and any custom domains stop. The GitHub webhook is removed.</li>
          <li>Environment variables and the deploy history are deleted.</li>
          <li>Managed databases attached to it are not deleted; detach or delete them from the infrastructure page.</li>
          <li>Built images stay in your registry until the infrastructure is deleted.</li>
        </ul>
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
