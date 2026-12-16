'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { adapterFor } from '@/lib/providers';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';

type DeleteInfraDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  infraName: string;
  cloudProvider: string;
  deleting: boolean;
  onConfirm: () => void;
};

export function DeleteInfraDialog({ open, onOpenChange, infraName, cloudProvider, deleting, onConfirm }: DeleteInfraDialogProps) {
  const adapter = adapterFor(cloudProvider);
  const [typed, setTyped] = useState('');
  const matches = typed.trim() === infraName;
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) setTyped('');
        onOpenChange(next);
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Delete infrastructure</DialogTitle>
          <DialogDescription>
            Launchpad destroys what it created in your {adapter.accountNoun} for <span className="font-mono text-foreground">{infraName}</span>. This cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          <li>Network, load balancer, cluster, registry and builder are removed. Billing for them stops.</li>
          <li>Apps and their URLs stop. Managed databases take a final snapshot, then are deleted.</li>
          <li>Resources you created yourself in the account are not touched.</li>
          <li>Launchpad’s role stays until you remove it: see{' '}
            <a href={adapter.revokeUrl} target="_blank" rel="noopener noreferrer" className="underline hover:text-foreground">Remove Launchpad from this {adapter.accountNoun}</a>.
          </li>
        </ul>
        <Field id="delete-infra-name" label="Type the infrastructure name to confirm" hint={infraName}>
          <Input
            id="delete-infra-name"
            autoComplete="off"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            aria-describedby="delete-infra-name-hint"
            className="font-mono"
          />
        </Field>
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onConfirm} disabled={deleting || !matches}>
            {deleting ? 'Deleting…' : 'Delete infrastructure'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
