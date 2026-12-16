'use client';

import { useEffect, useRef, useState } from 'react';
import { Loader2, Terminal } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { CommandBlock } from '@/components/ui/command-block';
import { Notice } from '@/components/ui/notice';
import { infrastructureOpsApi } from '@/lib/api/infrastructure-ops';
import { getOnboardingMisconfiguration, withPinnedScriptDownloads } from '@/lib/onboarding-scripts';
import type { CustomerVerify, NukeReportToken } from '@/types/infrastructure';

/** A command with the pinned download of the removal script it names in front, so it runs on a machine that has nothing. */
export function downloadableCommand(command: string): string {
  return getOnboardingMisconfiguration() ? command : withPinnedScriptDownloads(command);
}

/**
 * After a finished run, what only the customer can remove: one command that downloads the removal
 * script, removes those items, checks the account read-only and reports back. Launchpad then
 * updates the certificate (the dialog keeps polling while it waits).
 */
export function NukeCustomerRun({
  infraId,
  customerVerify,
  onIssued,
}: {
  infraId: string;
  customerVerify?: CustomerVerify;
  onIssued: () => void;
}) {
  const [token, setToken] = useState<NukeReportToken | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const misconfigured = getOnboardingMisconfiguration();
  const tokenRef = useRef<HTMLDivElement>(null);

  // The button that fetched the command is gone once it shows; keep focus inside the dialog, on the command.
  useEffect(() => {
    if (token) tokenRef.current?.focus();
  }, [token]);

  const fetchToken = async () => {
    setLoading(true);
    setError(null);
    try {
      setToken(await infrastructureOpsApi.getNukeReportToken(infraId, window.location.origin));
      onIssued();
    } catch (e: unknown) {
      const err = e as { response?: { data?: { error?: string } } };
      setError(err.response?.data?.error || 'Could not prepare the command. Try again in a moment.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <section aria-label="Remove the rest yourself" className="space-y-3">
      {customerVerify &&
        (customerVerify.ok ? (
          <Notice tone="success" title="Your removal script reported back: nothing is left">
            The certificate above is updated.
          </Notice>
        ) : (
          <Notice tone="warning" title={`Your removal script found ${customerVerify.leftovers.length} item${customerVerify.leftovers.length === 1 ? '' : 's'} still present`}>
            Run the same command again, or remove them with the commands above.
          </Notice>
        ))}

      {!(customerVerify?.ok) && (
        <>
          {misconfigured && <Notice tone="warning" title="Script download is not configured">{misconfigured}</Notice>}
          {!token && (
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="outline" size="sm" onClick={fetchToken} disabled={loading || !!misconfigured}>
                {loading ? <Loader2 className="size-3.5 animate-spin" aria-hidden="true" /> : <Terminal className="size-3.5" aria-hidden="true" />}
                {loading ? 'Preparing…' : 'Get the removal command'}
              </Button>
              <p className="text-xs text-muted-foreground">One command removes what is left and reports back here.</p>
            </div>
          )}
          {error && <Notice tone="info" title="No removal command">{error}</Notice>}
          {token && (
            <div ref={tokenRef} tabIndex={-1} className="space-y-2 outline-none">
              <CommandBlock title="Removal command" label="Removal command" code={downloadableCommand(token.command)} />
              <p className="text-xs text-muted-foreground">
                Run it in the shell you use for your account. It downloads the script, removes what is left, checks read-only and sends the result back, so this page updates on its own.
                If it exits with code 4 the report was not accepted; run the same command again. It works until {new Date(token.expires_at).toLocaleDateString()}.
              </p>
              {!customerVerify && (
                <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Loader2 className="size-3 animate-spin" aria-hidden="true" /> Waiting for the script to report back…
                </p>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
