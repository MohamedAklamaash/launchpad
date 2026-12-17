import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Copy, Check } from 'lucide-react';
import { ScriptSourceLinks } from '@/components/script-source-links';
import { SetupCommand } from '../_lib/use-setup-command';
import { Banner } from './banner';
import { adapterFor } from '@/lib/providers';
import { ConsentStep } from '../../new/_components/consent-step';
import { ConnectModePicker } from '@/components/connect-mode-picker';

type SetupCommandDialogProps = {
  setupCommand: SetupCommand | null;
  copied: boolean;
  infraCode: string;
  cloudProvider?: string | null;
  onClose: () => void;
  onCopy: () => void;
  onConnectMode?: (mode: string) => void;
};

export function SetupCommandDialog({ setupCommand, copied, infraCode, cloudProvider, onClose, onCopy, onConnectMode }: SetupCommandDialogProps) {
  const connectModes = adapterFor(cloudProvider).onboarding.connectModes;
  return (
    <Dialog open={!!setupCommand} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Setup command</DialogTitle>
        </DialogHeader>
        {setupCommand?.misconfig ? (
          <p className="text-xs text-destructive">{setupCommand.misconfig}</p>
        ) : (
          <div className="space-y-3">
            {setupCommand?.consent && adapterFor(cloudProvider).onboarding.consent && (
              <ConsentStep
                link={setupCommand.consent}
                copy={adapterFor(cloudProvider).onboarding.consent!}
                granted={Boolean(setupCommand.consentStatus?.granted)}
              />
            )}
            {connectModes && setupCommand?.connectMode && onConnectMode && (
              <ConnectModePicker providerId={adapterFor(cloudProvider).id} modes={connectModes} value={setupCommand.connectMode} onChange={onConnectMode} />
            )}
            <Banner tone="warning">
              <p className="text-xs">
                This creates a new one-time token, valid for 24 hours, and any earlier token for this infrastructure stops working. On a laptop, start the command with a space or run <code className="font-mono">history -d</code> afterwards so it stays out of your shell history. Run the command in {adapterFor(cloudProvider).credentialsHint} <span className="font-mono">{infraCode}</span>.
              </p>
            </Banner>
            <div className="relative">
              <pre tabIndex={0} aria-label="Setup command" className="overflow-x-auto whitespace-pre rounded-md border border-border bg-surface-1 px-3 py-2.5 pr-9 font-mono text-xs text-foreground">{setupCommand?.invocation}</pre>
              <button
                onClick={onCopy}
                aria-label="Copy command"
                className="absolute right-2 top-2 rounded-sm text-muted-foreground transition-colors hover:text-foreground"
              >
                {copied ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
              </button>
            </div>
            {setupCommand?.script && <ScriptSourceLinks script={setupCommand.script} />}
          </div>
        )}
        <div className="flex gap-2 justify-end mt-2">
          <Button variant="outline" onClick={onClose}>Done</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
