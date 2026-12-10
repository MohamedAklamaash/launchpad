import { Button } from '@/components/ui/button';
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
  deleting: boolean;
  onConfirm: () => void;
};

export function DeleteInfraDialog({ open, onOpenChange, infraName, deleting, onConfirm }: DeleteInfraDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Delete infrastructure</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Delete <span className="font-mono text-foreground">{infraName}</span>? Terraform will destroy every AWS resource it created in your account. This can’t be undone.
        </p>
        <p className="text-xs text-muted-foreground">
          To also remove the Launchpad role from your AWS account afterwards, see{' '}
          <a href="https://github.com/MohamedAklamaash/launchpad/blob/main/docs/IAM_POLICIES.md#revoking-access" target="_blank" rel="noopener noreferrer" className="underline hover:text-foreground">Remove Launchpad from this AWS account</a>.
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
