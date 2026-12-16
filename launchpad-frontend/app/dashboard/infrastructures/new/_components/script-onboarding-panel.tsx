import Link from 'next/link';
import { Copy, Check, ExternalLink, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { CommandBlock, type CommandStatus } from '@/components/ui/command-block';
import { Notice } from '@/components/ui/notice';
import { InfrastructureCreateResponse } from '@/types/infrastructure';
import { ScriptSourceLinks } from '@/components/script-source-links';
import { resolveOnboardingScript } from '@/lib/onboarding-scripts';
import { adapterFor } from '@/lib/providers';
import { elapsedText, type ConnectPoll } from '../_lib/use-connected-poll';

const TROUBLESHOOT_HREF = '/docs/troubleshooting#onboarding-script';

function commandStatus(poll: ConnectPoll, accountNoun: string, actions: React.ReactNode): CommandStatus | undefined {
  switch (poll.state) {
    case 'waiting':
      return {
        state: 'waiting',
        text: `Waiting for the script to call back (${elapsedText(poll.elapsedSec)})`,
        etaText: 'Usually under two minutes once you run it',
      };
    case 'timeout':
      return {
        state: 'timeout',
        text: `Still waiting after ${Math.round(poll.elapsedSec / 60)} minutes`,
        etaText: 'If the script printed an error, the help below covers the usual causes',
        actions,
      };
    case 'connected':
      return { state: 'done', text: `${accountNoun[0].toUpperCase()}${accountNoun.slice(1)} connected` };
    case 'failed':
      return { state: 'failed', text: 'The connection did not go through' };
  }
}

export function ScriptOnboardingPanel({
  createdInfra,
  poll,
  onboardingMisconfig,
  bootstrapScript,
  copiedKey,
  copy,
  reissuing,
  onReissue,
}: {
  createdInfra: InfrastructureCreateResponse;
  poll: ConnectPoll;
  onboardingMisconfig: string | null;
  bootstrapScript: ReturnType<typeof resolveOnboardingScript> | null;
  copiedKey: string | null;
  copy: (text: string, key: string) => void;
  reissuing: boolean;
  onReissue: () => void;
}) {
  const meta = adapterFor(createdInfra.cloud_provider);
  const stuck = poll.state === 'timeout';
  const actions = (
    <Link href={TROUBLESHOOT_HREF} className="inline-flex items-center gap-1 rounded-sm text-xs font-medium text-foreground hover:underline">
      Troubleshoot <ExternalLink className="size-3" aria-hidden="true" />
    </Link>
  );

  return (
    <>
      {onboardingMisconfig && (
        <Notice tone="warning" title="Onboarding is misconfigured">
          <p>{onboardingMisconfig}</p>
          <p className="mt-1">Your onboarding token and {meta.idLabel} are still valid. Use them with a copy of the bootstrap script you fetch yourself.</p>
          <div className="mt-2 space-y-1.5">
            {[
              { k: meta.idLabel, v: createdInfra.code, copyable: false, key: '' },
              { k: 'Infra ID', v: createdInfra.id, copyable: false, key: '' },
              { k: 'Onboarding token', v: createdInfra.onboarding_token, copyable: true, key: 'token' },
            ].map((row) => (
              <div key={row.k} className="flex items-center gap-2">
                <span className="w-28 shrink-0 text-xs text-muted-foreground">{row.k}</span>
                <code className="break-all font-mono text-xs text-foreground">{row.v}</code>
                {row.copyable && (
                  <button type="button" aria-label={`Copy ${row.k}`} onClick={() => copy(row.v, row.key)} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                    {copiedKey === row.key ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
                  </button>
                )}
              </div>
            ))}
          </div>
        </Notice>
      )}

      {bootstrapScript && (
        <div className="space-y-3">
          <CommandBlock
            title={bootstrapScript.label}
            label="Onboarding command"
            code={bootstrapScript.invocation}
            status={commandStatus(poll, meta.accountNoun, actions)}
          />
          <p className="text-xs text-muted-foreground">
            The token in this command is single-use and valid for 24 hours; it is used up once setup succeeds. Need a new one later? Open the
            infrastructure page and choose <span className="font-medium text-foreground">Show setup command</span>.
            {meta.cloudShellUrl ? ` ${meta.cloudShell} sessions are not saved, so the token does not linger there.` : ' On your own machine, start the command with a space so it stays out of your shell history.'}
          </p>
          <ScriptSourceLinks script={bootstrapScript} />
        </div>
      )}

      {stuck && (
        <Notice tone="warning" title="Nothing has called back yet. The usual causes:">
          <ul className="list-disc space-y-1 pl-4">
            <li>
              The shell is signed in to a different {meta.accountNoun} than <span className="font-mono text-foreground">{createdInfra.code}</span>. The script stops before changing anything and says so.
            </li>
            <li>The token was already used, or it expired. Get a fresh command below and run it again.</li>
            <li>A permission or organization policy blocked a step. The script prints the failing check; the troubleshooting page lists each one with its fix.</li>
          </ul>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" onClick={onReissue} disabled={reissuing}>
              <RefreshCw className={reissuing ? 'size-3.5 animate-spin' : 'size-3.5'} aria-hidden="true" />
              {reissuing ? 'Preparing…' : 'Get a fresh command'}
            </Button>
            <Link href={TROUBLESHOOT_HREF} className="text-xs font-medium text-foreground hover:underline">Open the troubleshooting guide</Link>
          </div>
        </Notice>
      )}
    </>
  );
}
