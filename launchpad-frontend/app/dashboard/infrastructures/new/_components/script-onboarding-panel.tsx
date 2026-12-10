import { ShieldAlert, Terminal, Copy, Check } from 'lucide-react';
import { InfrastructureCreateResponse } from '@/types/infrastructure';
import { ScriptSourceLinks } from '@/components/script-source-links';
import { resolveOnboardingScript } from '@/lib/onboarding-scripts';
import { adapterFor } from '@/lib/providers';

export function ScriptOnboardingPanel({ createdInfra, onboardingMisconfig, bootstrapScript, copiedKey, copy }: {
  createdInfra: InfrastructureCreateResponse;
  onboardingMisconfig: string | null;
  bootstrapScript: ReturnType<typeof resolveOnboardingScript> | null;
  copiedKey: string | null;
  copy: (text: string, key: string) => void;
}) {
  const meta = adapterFor(createdInfra.cloud_provider);
  return (
    <>
      <div className="flex items-start gap-3 rounded-lg border border-warning/30 bg-warning/10 p-4">
        <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" />
        <div className="space-y-0.5">
          <p className="text-sm font-medium text-foreground">This token is shown once</p>
          <p className="text-xs text-muted-foreground">
            Valid for 24 hours, single-use, and used up once setup succeeds. If you leave this page or it expires, open the
            infrastructure page and click Show setup command for a fresh token. On a laptop, start the command with a space
            or run <code className="font-mono">history -d</code> afterwards so the token stays out of your shell history;
            {' '}{meta.cloudShell} sessions are ephemeral.
          </p>
        </div>
      </div>

      {onboardingMisconfig && (
        <div className="flex items-start gap-3 rounded-lg border border-warning/30 bg-warning/10 p-4">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" />
          <div className="space-y-1 flex-1">
            <p className="text-sm font-medium text-foreground">Onboarding is misconfigured</p>
            <p className="text-xs text-muted-foreground">{onboardingMisconfig}</p>
            <p className="text-xs text-muted-foreground">
              Your onboarding token and {meta.idLabel} are still valid. Use them with a copy of the bootstrap script you fetch yourself.
            </p>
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
          </div>
        </div>
      )}

      {bootstrapScript && (
        <div className="space-y-3 rounded-lg border border-border bg-card p-4">
          <div className="flex items-start gap-3">
            <Terminal className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <div className="space-y-0.5 flex-1 min-w-0">
              <p className="text-sm font-medium text-foreground">{bootstrapScript.label}</p>
              <p className="text-xs text-muted-foreground">{bootstrapScript.description}</p>
            </div>
            <button type="button" aria-label="Copy command" onClick={() => copy(bootstrapScript!.invocation, 'bootstrap')} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
              {copiedKey === 'bootstrap' ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
            </button>
          </div>
          <pre tabIndex={0} aria-label="Onboarding command" className="overflow-x-auto whitespace-pre rounded-md border border-border bg-surface-1 px-3 py-2.5 font-mono text-xs text-foreground">{bootstrapScript.invocation}</pre>
          <ScriptSourceLinks script={bootstrapScript} />
        </div>
      )}
    </>
  );
}
