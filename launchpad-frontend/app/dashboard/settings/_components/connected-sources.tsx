"use client";

import { useEffect, useId, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { SourceMark } from "@/components/source-mark";
import { describeApiError } from "@/lib/api-error";
import { sourcesApi, type SourceConnection } from "@/lib/api/sources";
import { useSourceProviders } from "@/lib/use-source-providers";
import { useSourceConnections } from "@/lib/use-source-connections";
import {
  clearNeedsReconnect,
  connectedOn,
  connectionStatus,
  disconnectCopy,
  readNeedsReconnect,
  signInMethodIds,
  STATUS_LABEL,
  type ConnectionStatus,
} from "@/lib/source-connections";
import { connectKind, linkErrorMessage, type SourceProviderCap } from "@/lib/source-providers";
import { cn } from "@/lib/utils";
import type { User } from "@/types/auth";

const SourceTokenForm = dynamic(() => import("@/components/source-token-form").then((m) => m.SourceTokenForm), { ssr: false });

const SETTLE_ATTEMPTS = 6;
const SETTLE_DELAY_MS = 1000;

const CHIP_TONE: Record<ConnectionStatus, string> = {
  connected: "border-success/40 text-success",
  needs_reconnect: "border-warning/45 text-warning",
  not_connected: "border-border text-muted-foreground",
};

function Chip({ status }: { status: ConnectionStatus }) {
  return (
    <span className={cn("rounded-sm border bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4", CHIP_TONE[status])}>
      {STATUS_LABEL[status]}
    </span>
  );
}

function takeLinkOutcome(): { linked: boolean; error: string | null; provider: string } {
  const params = new URLSearchParams(window.location.search);
  const provider = params.get("source_linked") ?? params.get("source_provider") ?? "github";
  const linked = params.get("github") === "linked" || params.get("source_linked") !== null;
  const error = params.get("github_error") ?? params.get("source_error");
  if (linked || error) {
    for (const key of ["github", "github_error", "source_linked", "source_error", "source_provider"]) params.delete(key);
    const rest = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${rest ? `?${rest}` : ""}`);
  }
  return { linked, error, provider };
}

function useLinkReturn(connections: SourceConnection[] | null, reload: () => Promise<void>) {
  const [waiting, setWaiting] = useState(false);
  const latest = useRef(connections);
  useEffect(() => {
    latest.current = connections;
  }, [connections]);
  useEffect(() => {
    const { linked, error, provider } = takeLinkOutcome();
    if (error) toast.error(linkErrorMessage(error), { id: "source-link" });
    if (linked) {
      clearNeedsReconnect(provider);
      toast.success(provider === "github" ? "GitHub connected." : "Source connected.", { id: "source-link" });
      setWaiting(true);
    }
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

function DisconnectDialog({
  provider,
  connection,
  signsInWithIt,
  onClose,
  onDone,
}: {
  provider: SourceProviderCap;
  connection: SourceConnection;
  signsInWithIt: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const copy = disconnectCopy(provider.label, connection.applications ?? [], signsInWithIt);

  const confirm = async () => {
    setBusy(true);
    try {
      if (provider.oauth && !provider.connect) await sourcesApi.disconnectOAuth(provider.oauth.path);
      else await sourcesApi.disconnect(provider.id, connection.base_url);
      onDone();
      toast.success(`${provider.label} disconnected.`);
    } catch (err: unknown) {
      toast.error(describeApiError(err, `Could not disconnect ${provider.label}. Try again.`).message);
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">{copy.title}</DialogTitle>
          <DialogDescription>{copy.body[0]}</DialogDescription>
        </DialogHeader>
        {copy.body.slice(1).map((line) => (
          <p key={line} className="text-sm text-muted-foreground">{line}</p>
        ))}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button type="button" variant="destructive" disabled={busy} onClick={confirm}>
            {busy ? "Disconnecting…" : `Disconnect ${provider.label}`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function SourceRow({
  provider,
  connection,
  needsReconnect: clientNeedsReconnect,
  signsInWithIt,
  onChanged,
  onDisconnected,
}: {
  provider: SourceProviderCap;
  connection: SourceConnection | undefined;
  needsReconnect: boolean;
  signsInWithIt: boolean;
  onChanged: () => void;
  onDisconnected: (provider: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [tokenOpen, setTokenOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const panelId = useId();
  const kind = connectKind(provider);
  const needsReconnect = clientNeedsReconnect || connection?.status === "needs_reconnect";
  const status = connectionStatus(connection, needsReconnect);
  const verb = connection ? "Reconnect" : "Connect";
  const since = connectedOn(connection?.created_at);

  const connect = async () => {
    if (kind === "token") return setTokenOpen((open) => !open);
    if (kind !== "oauth" || !provider.oauth) return;
    setBusy(true);
    try {
      await sourcesApi.startOAuth(provider.oauth.path);
    } catch (err: unknown) {
      setBusy(false);
      toast.error(describeApiError(err, `Could not start connecting ${provider.label}.`).message);
    }
  };

  return (
    <li className="space-y-3 px-4 py-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <SourceMark id={provider.id} size={20} />
          <div className="min-w-0">
            <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-foreground">
              <span>{provider.label}</span>
              <Chip status={status} />
            </p>
            {connection && (
              <p className="mt-0.5 truncate text-xs text-muted-foreground">
                {connection.account_label && <span className="font-mono text-foreground">{connection.account_label}</span>}
                {connection.account_label && since && " · "}
                {since && <>Connected {since}</>}
              </p>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {kind !== "none" && (!connection || needsReconnect) && (
            <Button type="button" size="sm" disabled={busy} aria-expanded={kind === "token" ? tokenOpen : undefined}
              aria-controls={kind === "token" ? panelId : undefined} onClick={connect}>
              {busy ? `Opening ${provider.label}…` : `${verb} ${provider.label}`}
            </Button>
          )}
          {connection && (
            <Button type="button" variant="outline" size="sm" onClick={() => setConfirming(true)}>
              Disconnect {provider.label}
            </Button>
          )}
        </div>
      </div>
      {provider.oauth && provider.connect && !connection && (
        <button type="button" aria-expanded={tokenOpen} aria-controls={panelId} onClick={() => setTokenOpen((open) => !open)}
          className="rounded-sm text-xs font-medium text-foreground underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
          Use an access token instead
        </button>
      )}
      {provider.connect && tokenOpen && (
        <div id={panelId} className="rounded-md border border-border bg-surface-1 p-4">
          <SourceTokenForm
            providerId={provider.id}
            label={provider.label}
            connect={provider.connect}
            onCancel={() => setTokenOpen(false)}
            onConnected={() => {
              clearNeedsReconnect(provider.id);
              setTokenOpen(false);
              toast.success(`${provider.label} connected.`);
              onChanged();
            }}
          />
        </div>
      )}
      {confirming && connection && (
        <DisconnectDialog
          provider={provider}
          connection={connection}
          signsInWithIt={signsInWithIt}
          onClose={() => setConfirming(false)}
          onDone={() => {
            clearNeedsReconnect(provider.id);
            setConfirming(false);
            onDisconnected(provider.id);
          }}
        />
      )}
    </li>
  );
}

function SignInMethods({ user, providers, connected }: { user: User; providers: SourceProviderCap[]; connected: SourceConnection[] }) {
  const linked = signInMethodIds(user);
  const linkable = providers.filter((p) => p.oauth);
  const [busy, setBusy] = useState<string | null>(null);

  const link = async (provider: SourceProviderCap) => {
    if (!provider.oauth) return;
    setBusy(provider.id);
    try {
      await sourcesApi.startOAuth(provider.oauth.path);
    } catch (err: unknown) {
      setBusy(null);
      toast.error(describeApiError(err, `Could not start linking ${provider.label}.`).message);
    }
  };

  return (
    <div className="space-y-2">
      <h3 id="sign-in-methods-heading" className="text-sm font-medium text-foreground">Sign-in methods</h3>
      <ul aria-labelledby="sign-in-methods-heading" className="panel-inset divide-y divide-border rounded-lg">
        <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <p className="text-sm text-foreground">Email and password</p>
          <span className="font-mono text-xs text-muted-foreground">{linked.includes("email") ? "In use" : "Not set"}</span>
        </li>
        {linkable.map((p) => {
          const isLinked = linked.includes(p.id) || connected.some((c) => c.provider === p.id);
          return (
            <li key={p.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <p className="flex items-center gap-2.5 text-sm text-foreground">
                <SourceMark id={p.id} size={16} />
                {p.label}
              </p>
              {isLinked ? (
                <span className="font-mono text-xs text-muted-foreground">Linked</span>
              ) : (
                <Button type="button" size="sm" variant="outline" disabled={busy !== null} onClick={() => link(p)}>
                  Link {p.label}
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function ConnectedSources({ user }: { user: User }) {
  const providers = useSourceProviders();
  const { connections, setConnections, reload } = useSourceConnections();
  const [needsReconnect, setNeedsReconnect] = useState<Set<string>>(new Set());
  useLinkReturn(connections, reload);
  useEffect(() => setNeedsReconnect(readNeedsReconnect()), [connections]);
  const forgetProvider = (id: string) => setConnections((list) => (list ?? []).filter((c) => c.provider !== id));
  const signIn = signInMethodIds(user);

  return (
    <section className="space-y-3" aria-labelledby="connected-sources-heading">
      <h2 id="connected-sources-heading" className="font-display text-lg font-semibold text-foreground">
        Connected accounts
      </h2>
      <div className="panel space-y-5 rounded-lg p-5">
        <p className="text-sm text-muted-foreground">
          Where Launchpad reads your code from. This is separate from how you sign in: connect any of
          these whichever way you signed in.
        </p>
        {connections === null ? (
          <p className="text-sm text-muted-foreground" role="status">Loading connections…</p>
        ) : (
          <ul aria-label="Connected accounts" className="panel-inset divide-y divide-border rounded-lg">
            {providers.map((provider) => {
              const connection = connections.find((c) => c.provider === provider.id);
              return (
                <SourceRow
                  key={provider.id}
                  provider={provider}
                  connection={connection}
                  needsReconnect={needsReconnect.has(provider.id)}
                  signsInWithIt={signIn.includes(provider.id) && !!provider.oauth}
                  onChanged={() => void reload()}
                  onDisconnected={forgetProvider}
                />
              );
            })}
          </ul>
        )}
        <SignInMethods user={user} providers={providers} connected={connections ?? []} />
      </div>
    </section>
  );
}
