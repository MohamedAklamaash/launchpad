import { Button } from '@/components/ui/button';
import { adapterFor } from '@/lib/providers';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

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
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Delete infrastructure</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Delete <span className="font-mono text-foreground">{infraName}</span>? Launchpad will destroy every cloud resource it created in your account. This can’t be undone.
        </p>
        <p className="text-xs text-muted-foreground">
          To also remove Launchpad’s access from your {adapter.accountNoun} afterwards, see{' '}
          <a href={adapter.revokeUrl} target="_blank" rel="noopener noreferrer" className="underline hover:text-foreground">Remove Launchpad from this {adapter.accountNoun}</a>.
        </p>
        <div className="flex gap-2 justify-end mt-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onConfirm} disabled={deleting}>
            {deleting ? 'Deleting…' : 'Delete'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
