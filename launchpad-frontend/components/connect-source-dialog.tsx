'use client';

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { SourceTokenForm } from '@/components/source-token-form';
import type { SourceConnection } from '@/lib/api/sources';
import type { SourceConnect } from '@/lib/source-providers';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  providerId: string;
  label: string;
  connect: SourceConnect;
  onConnected: (connection: SourceConnection) => void;
}

export function ConnectSourceDialog({ open, onOpenChange, providerId, label, connect, onConnected }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Connect {label}</DialogTitle>
          <DialogDescription>
            Launchpad reads your {label} repositories with a token you create.
          </DialogDescription>
        </DialogHeader>
        <SourceTokenForm
          providerId={providerId}
          label={label}
          connect={connect}
          onCancel={() => onOpenChange(false)}
          onConnected={(connection) => {
            onConnected(connection);
            onOpenChange(false);
          }}
        />
      </DialogContent>
    </Dialog>
  );
}
