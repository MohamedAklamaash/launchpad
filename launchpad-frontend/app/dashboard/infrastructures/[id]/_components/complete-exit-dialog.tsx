import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

type CompleteExitDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  infraName: string;
  completing: boolean;
  onConfirm: () => void;
};

export function CompleteExitDialog({ open, onOpenChange, infraName, completing, onConfirm }: CompleteExitDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Complete exit</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          This removes the platform DNS records for <span className="font-mono text-foreground">{infraName}</span> and marks it exited.
          Your cloud resources keep running; only Launchpad&apos;s own DNS zone changes, so platform hostnames stop resolving.
          This can’t be undone. Download the exit export first if you haven’t already.
        </p>
        <div className="flex gap-2 justify-end mt-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={onConfirm} disabled={completing}>
            {completing ? 'Completing…' : 'Complete exit'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
