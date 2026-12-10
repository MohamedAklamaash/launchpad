import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

type ExitExportDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  infraName: string;
  downloading: boolean;
  onDownload: () => void;
};

export function ExitExportDialog({ open, onOpenChange, infraName, downloading, onDownload }: ExitExportDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Download exit export</DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Downloads a handover archive for <span className="font-mono text-foreground">{infraName}</span>: inventory and ARNs,
          revocation instructions, a Terraform bundle, redacted task definitions or Kubernetes manifests, the CI buildspec,
          and a list of GitHub webhooks to remove. Every environment value is redacted, and nothing is changed in your cloud account.
        </p>
        <p className="text-xs text-muted-foreground">
          This needs a sign-in from the last 10 minutes. If yours is older, you are signed out on every device and asked to
          sign in again before the download starts.
        </p>
        <div className="flex gap-2 justify-end mt-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={onDownload} disabled={downloading}>
            {downloading ? 'Preparing…' : 'Download'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
