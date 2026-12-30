"use client";

import { createElement, useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ConnectSourceDialog } from "@/components/connect-source-dialog";
import { describeApiError } from "@/lib/api-error";
import { sourcesApi, type SourceConnection } from "@/lib/api/sources";
import { useSourceProviders } from "@/lib/use-source-providers";
import {
  DEFAULT_SOURCE_PROVIDER,
  connectKind,
  linkErrorMessage,
  sourceIcon,
  sourceLabel,
  type SourceProviderCap,
} from "@/lib/source-providers";

const SETTLE_ATTEMPTS = 6;
const SETTLE_DELAY_MS = 1000;

function takeLinkOutcome(): { linked: boolean; error: string | null; connected: string } {
  const params = new URLSearchParams(window.location.search);
  const linked = params.get("github") === "linked" || params.get("source_linked") !== null;
  const error = params.get("github_error") ?? params.get("source_error");
  const label = params.get("source_linked") ?? "GitHub";
  if (linked || error) {
    for (const key of ["github", "github_error", "source_linked", "source_error", "source_provider"]) params.delete(key);
    const rest = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${rest ? `?${rest}` : ""}`);
  }
  return { linked, error, connected: label };
}

function useConnections() {
  const [connections, setConnections] = useState<SourceConnection[] | null>(null);
  const reload = useCallback(
    () =>
      sourcesApi
        .connections()
        .then(setConnections)
        .catch(() => setConnections((current) => current ?? [])),
    [],
  );
  useEffect(() => {
    void reload();
  }, [reload]);
  return { connections, setConnections, reload };
}

function useLinkReturn(
  connections: SourceConnection[] | null,
  reload: () => Promise<void>,
  providers: SourceProviderCap[],
) {
  const [waiting, setWaiting] = useState(false);
  const latest = useRef(connections);
  useEffect(() => {
    latest.current = connections;
  }, [connections]);
  useEffect(() => {
    const { linked, error, connected } = takeLinkOutcome();
    if (error) toast.error(linkErrorMessage(error), { id: "source-link" });
    if (linked) {
      toast.success(`${sourceLabel(providers, connected === "GitHub" ? DEFAULT_SOURCE_PROVIDER : connected)} connected.`, { id: "source-link" });
      setWaiting(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!waiting) return;
    let start: number | null = null;
    let attempts = 0;
    const timer = setInterval(() => {
      const count = latest.current?.length ?? null;
      if (count !== null) start ??= count;
      if ((count !== null && start !== null && count > start) || attempts >= SETTLE_ATTEMPTS) {
        setWaiting(false);
        return;
      }
      attempts += 1;
      void reload();
    }, SETTLE_DELAY_MS);
    return () => clearInterval(timer);
  }, [waiting, reload]);
}

function SourceRow({
  provider,
  connection,
  onChanged,
  onDisconnected,
}: {
  provider: SourceProviderCap;
  connection: SourceConnection | undefined;
  onChanged: () => void;
  onDisconnected: (provider: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const kind = connectKind(provider);
  const needsReconnect = connection?.status === "needs_reconnect";

  const connect = async () => {
    if (kind === "token") return setDialogOpen(true);
    if (kind !== "oauth" || !provider.oauth) return;
    setBusy(true);
    try {
      await sourcesApi.startOAuth(provider.oauth.path);
    } catch (err: unknown) {
      setBusy(false);
      toast.error(describeApiError(err, `Could not start connecting ${provider.label}.`).message);
    }
  };

  const disconnect = async () => {
    if (!connection) return;
    setBusy(true);
    try {
      if (provider.oauth && !provider.connect) await sourcesApi.disconnectOAuth(provider.oauth.path);
      else await sourcesApi.disconnect(provider.id, connection.base_url);
      onDisconnected(provider.id);
      toast.success(`${provider.label} disconnected.`);
    } catch (err: unknown) {
      toast.error(describeApiError(err, `Could not disconnect ${provider.label}.`).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
      <div className="flex min-w-0 items-center gap-3">
        {createElement(sourceIcon(provider.id), { className: "size-4 shrink-0 text-muted-foreground", "aria-hidden": true })}
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">{provider.label}</p>
          <p className="data truncate text-xs text-muted-foreground">
            {connection
              ? needsReconnect
                ? `Reconnect needed${connection.account_label ? ` for ${connection.account_label}` : ""}`
                : `Connected${connection.account_label ? ` as ${connection.account_label}` : ""}`
              : "Not connected"}
          </p>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {connection && !needsReconnect && (
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={disconnect}>
            Disconnect {provider.label}
          </Button>
        )}
        {(!connection || needsReconnect) && kind !== "none" && (
          <Button type="button" size="sm" disabled={busy} onClick={connect}>
            {needsReconnect ? "Reconnect" : "Connect"} {provider.label}
          </Button>
        )}
        {(!connection || needsReconnect) && provider.oauth && provider.connect && (
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setDialogOpen(true)}>
            Use a token for {provider.label}
          </Button>
        )}
        {needsReconnect && (
          <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={disconnect}>
            Disconnect {provider.label}
          </Button>
        )}
      </div>
      {provider.connect && (
        <ConnectSourceDialog
          open={dialogOpen}
          onOpenChange={setDialogOpen}
          providerId={provider.id}
          label={provider.label}
          connect={provider.connect}
          onConnected={onChanged}
        />
      )}
    </li>
  );
}

export function ConnectedSources() {
  const providers = useSourceProviders();
  const { connections, setConnections, reload } = useConnections();
  useLinkReturn(connections, reload, providers);
  const forgetProvider = (id: string) =>
    setConnections((list) => (list ?? []).filter((c) => c.provider !== id));

  return (
    <section className="space-y-3" aria-labelledby="connected-sources-heading">
      <h2 id="connected-sources-heading" className="font-display text-lg font-semibold text-foreground">
        Connected sources
      </h2>
      <div className="panel space-y-3 rounded-lg p-5">
        <p className="text-sm text-muted-foreground">
          Where Launchpad reads your code from. This is separate from how you sign in: connect any of
          these whichever way you signed in.
        </p>
        {connections === null ? (
          <p className="text-sm text-muted-foreground" role="status">Loading connections…</p>
        ) : (
          <ul aria-label="Connected sources" className="panel-inset divide-y divide-border rounded-lg">
            {providers.map((provider) => (
              <SourceRow
                key={provider.id}
                provider={provider}
                connection={connections.find((c) => c.provider === provider.id)}
                onChanged={() => void reload()}
                onDisconnected={forgetProvider}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
