'use client';

import { useRef, useState } from 'react';
import { Check, Copy, ExternalLink, Terminal } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { adapterFor } from '@/lib/providers';
import { getOnboardingMisconfiguration, resolveScriptCommand } from '@/lib/onboarding-scripts';
import { ProviderMark } from '@/components/provider-mark';
import { providerOf } from '@/lib/cloud-providers';
import type { Infrastructure } from '@/types/infrastructure';

function connectionStatus(infra: Infrastructure): { label: string; tone: 'success' | 'brand' | 'muted' } {
  if (infra.exited_at) return { label: 'Exited', tone: 'muted' };
  if (infra.is_cloud_authenticated) return { label: 'Connected', tone: 'success' };
  return { label: 'Waiting for the setup script', tone: 'brand' };
}

function disconnectCommand(infra: Infrastructure): string | null {
  const { disconnect } = adapterFor(infra.cloud_provider);
  if (disconnect.script) {
    if (getOnboardingMisconfiguration()) return null;
    try {
      return resolveScriptCommand(disconnect.script.file, disconnect.script.env(infra)).invocation;
    } catch {
      return null;
    }
  }
  return disconnect.commands ? disconnect.commands(infra).join('\n') : null;
}

type ConnectionPanelProps = {
  infra: Infrastructure;
  isOwner: boolean;
  /** Opens the setup command for a connected infrastructure whose provider can reconnect in place. */
  onReconnect?: () => void;
  reconnecting?: boolean;
};

export function ConnectionPanel({ infra, isOwner, onReconnect, reconnecting = false }: ConnectionPanelProps) {
  const adapter = adapterFor(infra.cloud_provider);
  const canReconnect = isOwner && infra.is_cloud_authenticated && !infra.exited_at && adapter.features.reconnect && !!onReconnect;
  const status = connectionStatus(infra);
  const identity = infra.provider_identity ?? {};
  const fields = adapter.identityFields
    .map(({ key, label }) => ({ label, value: identity[key] ?? (key === adapter.identityFields[0].key ? infra.code : undefined) }))
    .filter((f): f is { label: string; value: string } => typeof f.value === 'string' && f.value.length > 0);
  const command = isOwner ? disconnectCommand(infra) : null;
  const [copied, setCopied] = useState(false);
  const resetRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const copy = () => {
    if (!command) return;
    navigator.clipboard.writeText(command).then(() => {
      if (resetRef.current) clearTimeout(resetRef.current);
      setCopied(true);
      resetRef.current = setTimeout(() => setCopied(false), 1500);
    });
  };

  return (
    <section aria-labelledby="connection-heading" className="rounded-lg border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <ProviderMark provider={providerOf(infra)} size={20} />
          <h2 id="connection-heading" className="truncate text-sm font-medium text-foreground">{adapter.accountNoun}</h2>
        </div>
        <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <span
            aria-hidden="true"
            className={cn(
              'size-1.5 rounded-full',
              status.tone === 'success' && 'bg-success',
              status.tone === 'brand' && 'animate-pulse bg-brand',
              status.tone === 'muted' && 'bg-muted-foreground',
            )}
          />
          {status.label}
        </span>
      </div>

      {fields.length > 0 && (
        <dl className="grid gap-x-6 gap-y-3 px-4 py-3 sm:grid-cols-2">
          {fields.map(({ label, value }) => (
            <div key={label} className="min-w-0">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="mt-0.5 break-all font-mono text-sm text-foreground">{value}</dd>
            </div>
          ))}
        </dl>
      )}

      {canReconnect && (
        <div className="flex flex-wrap items-start justify-between gap-3 border-t border-border px-4 py-3">
          <div className="min-w-0 space-y-0.5">
            <p className="text-xs font-medium text-foreground">Reconnect</p>
            <p className="text-xs text-muted-foreground">
              Run the setup command again on the same cluster to replace the token, the registry or the ingress namespace. Your apps stay as they are; the connection is checked again.
            </p>
          </div>
          <Button size="sm" variant="outline" onClick={onReconnect} disabled={reconnecting}>
            <Terminal className="size-3.5" /> {reconnecting ? 'Preparing…' : 'Show setup command'}
          </Button>
        </div>
      )}

      {isOwner && (
        <details className="group border-t border-border px-4 py-3">
          <summary className="cursor-pointer rounded-sm text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
            Disconnect this {adapter.accountNoun}
          </summary>
          <div className="mt-3 space-y-3">
            <p className="text-xs text-muted-foreground">{adapter.disconnect.note}</p>
            {command && (
              <div className="relative">
                <pre tabIndex={0} aria-label="Disconnect commands" className="overflow-x-auto whitespace-pre rounded-md border border-border bg-surface-1 px-3 py-2.5 pr-9 font-mono text-xs text-foreground">{command}</pre>
                <button
                  type="button"
                  aria-label="Copy disconnect commands"
                  onClick={copy}
                  className="absolute right-2 top-2 rounded-sm p-0.5 text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
                >
                  {copied ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
                </button>
              </div>
            )}
            <a href={adapter.revokeUrl} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 rounded-sm text-xs text-brand hover:underline">
              Full disconnect guide <ExternalLink className="size-3" />
            </a>
          </div>
        </details>
      )}
    </section>
  );
}
