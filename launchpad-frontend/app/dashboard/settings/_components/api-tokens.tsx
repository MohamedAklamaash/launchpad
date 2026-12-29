"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { RelativeTime } from "@/components/ui/relative-time";
import { apiTokenApi } from "@/lib/api/api-tokens";
import { describeApiError } from "@/lib/api-error";
import { useOrgRole } from "@/lib/use-org-role";
import { useOrgStore } from "@/lib/store/org";
import {
  type ApiToken,
  type CreatedApiToken,
  type TokenScope,
  DEFAULT_EXPIRY_DAYS,
  EXPIRY_CHOICES,
  NAME_MAX,
  SCOPE_LABEL,
  STATUS_LABEL,
  envSnippet,
  loginSnippet,
  nameError,
  tokenStatus,
} from "@/lib/api-tokens";

const SELECT_CLASS =
  "h-8 w-full min-w-0 rounded-md border border-input bg-transparent px-2.5 py-1 text-base outline-none transition-colors focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 md:text-sm dark:bg-input/20";

const SCOPES: { value: TokenScope; hint: string }[] = [
  { value: "read", hint: "List, get, logs and metrics." },
  { value: "deploy", hint: "Read, plus deploy, redeploy, rollback, sleep and wake." },
];

type Load = "loading" | "ready" | "disabled" | "error";

function CopyLine({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setFailed(false);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setFailed(true);
    }
  };
  return (
    <div className="space-y-1">
      <p className="text-xs text-muted-foreground">{label}</p>
      <div className="flex items-center gap-2">
        <code className="data min-w-0 flex-1 overflow-x-auto whitespace-nowrap rounded-md border border-border bg-surface-2 px-2.5 py-1.5 text-xs">
          {value}
        </code>
        <Button type="button" variant="outline" size="sm" onClick={copy} aria-label={`Copy ${label}`}>
          {copied ? <Check className="size-3.5" aria-hidden="true" /> : <Copy className="size-3.5" aria-hidden="true" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      {failed && <p role="alert" className="text-xs text-destructive">Could not copy. Select the text and copy it by hand.</p>}
    </div>
  );
}

export function ApiTokens() {
  const { org: activeOrg } = useOrgRole();
  const orgs = useOrgStore((s) => s.orgs);
  const [load, setLoad] = useState<Load>("loading");
  const [tokens, setTokens] = useState<ApiToken[]>([]);
  const [name, setName] = useState("");
  const [scope, setScope] = useState<TokenScope>("read");
  const [orgId, setOrgId] = useState("");
  const [days, setDays] = useState(DEFAULT_EXPIRY_DAYS);
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreatedApiToken | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<ApiToken | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const revealRef = useRef<HTMLHeadingElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      setTokens(await apiTokenApi.list());
      setLoad("ready");
    } catch (err) {
      setLoad(describeApiError(err, "").status === 404 ? "disabled" : "error");
    }
  }, []);

  useEffect(() => {
    apiTokenApi
      .list()
      .then((list) => {
        setTokens(list);
        setLoad("ready");
      })
      .catch((err) => setLoad(describeApiError(err, "").status === 404 ? "disabled" : "error"));
  }, []);

  useEffect(() => {
    if (created) revealRef.current?.focus();
  }, [created]);

  const selectedOrg = orgId || activeOrg?.id || "";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const problem = nameError(name);
    if (problem) {
      setFormError(problem);
      return;
    }
    setFormError(null);
    setCreating(true);
    try {
      const result = await apiTokenApi.create({
        name: name.trim(),
        scope,
        ...(selectedOrg ? { org_id: selectedOrg } : {}),
        expires_in_days: days,
      });
      setCreated(result);
      setName("");
      setNotice(`Token ${result.name} created.`);
      await refresh();
    } catch (err) {
      const info = describeApiError(err, "Could not create the token. Try again.");
      setFormError(
        info.status === 429
          ? "You have reached the limit of tokens. Revoke one you no longer use, then try again."
          : info.message,
      );
    } finally {
      setCreating(false);
    }
  };

  const dismiss = () => {
    setCreated(null);
    nameRef.current?.focus();
  };

  const confirmRevoke = async () => {
    if (!revokeTarget) return;
    setRevoking(true);
    setRevokeError(null);
    try {
      await apiTokenApi.revoke(revokeTarget.id);
      setNotice(`Token ${revokeTarget.name} revoked. It stopped working immediately.`);
      setRevokeTarget(null);
      await refresh();
    } catch (err) {
      setRevokeError(describeApiError(err, "Could not revoke the token. Try again.").message);
    } finally {
      setRevoking(false);
    }
  };

  return (
    <section className="space-y-3" aria-labelledby="api-tokens-heading">
      <h2 id="api-tokens-heading" className="font-display text-lg font-semibold text-foreground">
        API tokens
      </h2>
      <div className="panel space-y-5 rounded-lg p-5">
        <p className="text-sm text-muted-foreground">
          Use tokens with the launchpad CLI or the MCP server. A token acts as you, in one organization, with at most
          your role. Scopes: Read (list, get, logs, metrics) or Deploy (read plus deploy, redeploy, rollback, sleep,
          wake). Tokens can never delete anything, manage members or billing, or take cloud actions.
        </p>

        <p role="status" aria-live="polite" className="sr-only">{notice}</p>

        {load === "loading" && <p className="text-sm text-muted-foreground">Loading tokens…</p>}

        {load === "disabled" && (
          <p className="text-sm text-muted-foreground">API tokens are not enabled on this deployment.</p>
        )}

        {load === "error" && (
          <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-foreground">
            Could not load your tokens.{" "}
            <button type="button" className="underline underline-offset-2" onClick={() => { setLoad("loading"); void refresh(); }}>
              Try again
            </button>
          </p>
        )}

        {created && (
          <div role="region" aria-labelledby="token-reveal-heading" className="space-y-3 rounded-md border border-warning/30 bg-warning-soft p-4">
            <h3 id="token-reveal-heading" ref={revealRef} tabIndex={-1} className="text-sm font-medium text-foreground outline-none">
              Copy your new token now
            </h3>
            <p className="text-xs text-foreground">
              This is the only time Launchpad shows this token. If you lose it, revoke it and create another.
            </p>
            <CopyLine label="Token" value={created.token} />
            <CopyLine label="Sign in command" value={loginSnippet(created.token)} />
            <CopyLine label="Environment variable" value={envSnippet(created.token)} />
            <Button type="button" onClick={dismiss}>I have copied it</Button>
          </div>
        )}

        {(load === "ready") && (
          <>
            <form onSubmit={submit} className="space-y-4" noValidate aria-label="Create token">
              <div className="space-y-1.5">
                <Label htmlFor="token-name">Token name</Label>
                <Input
                  id="token-name"
                  ref={nameRef}
                  value={name}
                  maxLength={NAME_MAX}
                  autoComplete="off"
                  placeholder="CI pipeline"
                  onChange={(e) => setName(e.target.value)}
                  aria-invalid={!!formError && !!nameError(name)}
                />
              </div>

              <fieldset className="space-y-1.5">
                <legend className="text-sm font-medium text-foreground">Scope</legend>
                {SCOPES.map(({ value, hint }) => (
                  <label key={value} className="flex items-start gap-2 text-sm">
                    <input
                      type="radio"
                      name="token-scope"
                      value={value}
                      checked={scope === value}
                      onChange={() => setScope(value)}
                      className="mt-1"
                    />
                    <span>
                      <span className="font-medium text-foreground">{SCOPE_LABEL[value]}</span>
                      <span className="block text-xs text-muted-foreground">{hint}</span>
                    </span>
                  </label>
                ))}
              </fieldset>

              {orgs.length > 1 && (
                <div className="space-y-1.5">
                  <Label htmlFor="token-org">Organization</Label>
                  <select id="token-org" value={selectedOrg} onChange={(e) => setOrgId(e.target.value)} className={SELECT_CLASS}>
                    {orgs.map((o) => (
                      <option key={o.id} value={o.id}>{o.name}</option>
                    ))}
                  </select>
                </div>
              )}

              <div className="space-y-1.5">
                <Label htmlFor="token-expiry">Expires after</Label>
                <select id="token-expiry" value={days} onChange={(e) => setDays(Number(e.target.value))} className={SELECT_CLASS}>
                  {EXPIRY_CHOICES.map((c) => (
                    <option key={c.days} value={c.days}>{c.label}</option>
                  ))}
                </select>
              </div>

              {formError && (
                <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-foreground">
                  {formError}
                </p>
              )}
              <Button type="submit" disabled={creating}>{creating ? "Creating…" : "Create token"}</Button>
            </form>

            {tokens.length === 0 ? (
              <p className="text-sm text-muted-foreground">You have no API tokens yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <caption className="sr-only">Your API tokens</caption>
                  <thead>
                    <tr className="border-b border-border text-xs text-muted-foreground">
                      <th scope="col" className="py-2 pr-3 font-medium">Name</th>
                      <th scope="col" className="py-2 pr-3 font-medium">Scope</th>
                      <th scope="col" className="py-2 pr-3 font-medium">Organization</th>
                      <th scope="col" className="py-2 pr-3 font-medium">Created</th>
                      <th scope="col" className="py-2 pr-3 font-medium">Expires</th>
                      <th scope="col" className="py-2 pr-3 font-medium">Last used</th>
                      <th scope="col" className="py-2 pr-3 font-medium">Status</th>
                      <th scope="col" className="py-2 font-medium"><span className="sr-only">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {tokens.map((t) => {
                      const status = tokenStatus(t);
                      return (
                        <tr key={t.id}>
                          <th scope="row" className="py-2 pr-3 font-medium text-foreground">
                            {t.name}
                            <span className="data block text-xs font-normal text-muted-foreground">{t.token_prefix}…</span>
                          </th>
                          <td className="py-2 pr-3">{SCOPE_LABEL[t.scope]}</td>
                          <td className="py-2 pr-3">{t.org_name ?? "Unknown"}</td>
                          <td className="py-2 pr-3"><RelativeTime value={t.created_at} /></td>
                          <td className="py-2 pr-3">
                            {status === "expired" ? "Expired " : ""}
                            <RelativeTime value={t.expires_at} />
                          </td>
                          <td className="py-2 pr-3">
                            {t.last_used_at ? (
                              <>
                                <RelativeTime value={t.last_used_at} />
                                {t.last_used_ip && <span className="data block text-xs text-muted-foreground">{t.last_used_ip}</span>}
                              </>
                            ) : (
                              "Never"
                            )}
                          </td>
                          <td className="py-2 pr-3">{STATUS_LABEL[status]}</td>
                          <td className="py-2 text-right">
                            {status !== "revoked" && (
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                onClick={() => { setRevokeError(null); setRevokeTarget(t); }}
                                aria-label={`Revoke token ${t.name}`}
                              >
                                Revoke
                              </Button>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>

      <Dialog open={!!revokeTarget} onOpenChange={(o) => { if (!o && !revoking) setRevokeTarget(null); }}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle className="font-display text-xl font-semibold">Revoke token</DialogTitle>
            <DialogDescription>
              Anything using <span className="font-medium text-foreground">{revokeTarget?.name}</span> stops working
              immediately. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          {revokeError && (
            <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-foreground">
              {revokeError}
            </p>
          )}
          <div className="mt-2 flex justify-end gap-2">
            <Button variant="outline" onClick={() => setRevokeTarget(null)} disabled={revoking}>Cancel</Button>
            <Button variant="destructive" onClick={confirmRevoke} disabled={revoking}>
              {revoking ? "Revoking…" : "Revoke token"}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </section>
  );
}
