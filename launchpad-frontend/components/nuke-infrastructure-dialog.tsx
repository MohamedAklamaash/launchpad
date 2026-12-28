'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Notice } from '@/components/ui/notice';
import { CommandBlock } from '@/components/ui/command-block';
import { ProgressSteps } from '@/components/ui/progress-steps';
import type { TimelineStep } from '@/components/ui/status-timeline';
import { Badge } from '@/components/ui/badge';
import { downloadableCommand, NukeCustomerRun } from '@/components/nuke-customer-run';
import { Check, CircleAlert, ExternalLink, Loader2, Trash2 } from 'lucide-react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { infrastructureOpsApi } from '@/lib/api/infrastructure-ops';
import type { NukePhase, NukePlan, NukeResource, NukeResourceOwner, NukeResourceStatus, NukeStatus } from '@/types/infrastructure';
import { toast } from 'sonner';

const POLL_MS = 3000;

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  infraId: string;
  infraName: string;
  cloudProvider?: string | null;
  onNuked: () => void;
}

const OWNER_GROUPS: { owner: NukeResourceOwner; title: string }[] = [
  { owner: 'terraform', title: 'Cloud resources' },
  { owner: 'sweep', title: 'Strays found by tag' },
  { owner: 'access', title: "Launchpad's access" },
  { owner: 'data', title: "Launchpad's data" },
];

const PHASES: { phase: NukePhase; label: string }[] = [
  { phase: 'DESTROYING', label: 'Destroy resources' },
  { phase: 'SWEEPING', label: 'Sweep for strays' },
  { phase: 'VERIFYING', label: 'Verify nothing is left' },
  { phase: 'ACCESS_REVOKED', label: 'Remove access' },
  { phase: 'DELETED', label: 'Delete record' },
];

const STATUS_LABEL: Record<NukeResourceStatus, string> = {
  present: 'Present',
  deleted: 'Deleted',
  failed: 'Failed',
  retained: 'Kept',
  manual: 'Needs you',
};

const STATUS_CLASS: Record<NukeResourceStatus, string> = {
  present: 'text-muted-foreground',
  deleted: 'text-success',
  failed: 'text-destructive',
  retained: 'text-warning',
  manual: 'text-warning',
};

function usd(value: number | null | undefined): string {
  if (value == null) return 'cost unknown';
  return `$${value.toFixed(2)} per day`;
}

function phaseSteps(status: NukeStatus): TimelineStep[] {
  const done = status.status === 'COMPLETED';
  const failed = status.status === 'FAILED';
  const at = PHASES.findIndex((p) => p.phase === status.phase);
  return PHASES.map((p, i) => {
    if (done || (at >= 0 && i < at)) return { label: p.label, state: 'done' };
    if (i === Math.max(at, 0)) return { label: p.label, state: failed ? 'error' : 'current' };
    return { label: p.label, state: 'pending' };
  });
}

function ResourceRow({ resource }: { resource: NukeResource }) {
  return (
    <li className="flex items-start justify-between gap-3 px-3 py-2 text-xs">
      <div className="min-w-0">
        <p className="break-all text-foreground">
          <span className="text-muted-foreground">{resource.kind}</span> {resource.name || resource.id}
        </p>
        {(resource.location || resource.reason) && (
          <p className="break-words text-muted-foreground">{[resource.location, resource.reason].filter(Boolean).join(' · ')}</p>
        )}
        {resource.billable && <p className="tabular text-muted-foreground">{usd(resource.usd_per_day)}</p>}
      </div>
      <span className={`shrink-0 font-medium ${STATUS_CLASS[resource.status]}`}>{STATUS_LABEL[resource.status]}</span>
    </li>
  );
}

function ResourceGroups({ resources }: { resources: NukeResource[] }) {
  if (resources.length === 0) {
    return <p className="text-xs text-muted-foreground">Nothing was found to delete.</p>;
  }
  return (
    <div className="space-y-3">
      {OWNER_GROUPS.map(({ owner, title }) => {
        const items = resources.filter((r) => r.owner === owner);
        if (items.length === 0) return null;
        return (
          <section key={owner} aria-label={title} className="space-y-1.5">
            <h3 className="text-xs font-medium text-foreground">
              {title} <span className="text-muted-foreground">({items.length})</span>
            </h3>
            <ul className="divide-y divide-border rounded-lg border border-border bg-surface-1">
              {items.map((r, i) => (
                <ResourceRow key={`${r.kind}:${r.id}:${i}`} resource={r} />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

function ManualItems({ resources }: { resources: NukeResource[] }) {
  return (
    <div className="space-y-3">
      {resources.map((r, i) => (
        <div key={`${r.kind}:${r.id}:${i}`} className="space-y-2">
          <p className="break-all text-xs text-foreground">
            {r.kind} {r.name || r.id}
            {r.billable && <span className="text-muted-foreground">, {usd(r.usd_per_day)}</span>}
          </p>
          {r.reason && <p className="text-xs text-muted-foreground">{r.reason}</p>}
          {r.manual_commands.map((cmd, j) => (
            <CommandBlock key={j} title={`${r.kind} ${r.id}`} label={`Command to remove ${r.kind} ${r.id}`} code={downloadableCommand(cmd)} />
          ))}
          {r.link && (
            <a href={r.link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-xs text-brand underline underline-offset-2">
              Open the settings page <ExternalLink className="size-3" aria-hidden="true" />
            </a>
          )}
        </div>
      ))}
    </div>
  );
}

export function NukeInfrastructureDialog({ open, onOpenChange, infraId, infraName, onNuked }: Props) {
  const [confirmText, setConfirmText] = useState('');
  const [retainSnapshots, setRetainSnapshots] = useState(false);
  const [plan, setPlan] = useState<NukePlan | null>(null);
  const [planError, setPlanError] = useState<string | null>(null);
  const [planLoading, setPlanLoading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [status, setStatus] = useState<NukeStatus | null>(null);
  const [checkingExisting, setCheckingExisting] = useState(false);
  const [reportIssued, setReportIssued] = useState(false);
  const resultRef = useRef<HTMLHeadingElement>(null);

  const poll = useCallback(async () => {
    try {
      setStatus(await infrastructureApi.getNukeStatus(infraId));
    } catch {
      // keep the last known status; the next tick retries
    }
  }, [infraId]);

  useEffect(() => {
    if (!open) {
      setConfirmText('');
      setRetainSnapshots(false);
      setPlan(null);
      setPlanError(null);
      setStatus(null);
      setCheckingExisting(false);
      setReportIssued(false);
      return;
    }
    let cancelled = false;
    setCheckingExisting(true);
    infrastructureApi.getNukeStatus(infraId)
      .then((existing) => { if (!cancelled) setStatus(existing); })
      .catch(() => {})
      .finally(() => { if (!cancelled) setCheckingExisting(false); });
    return () => { cancelled = true; };
  }, [open, infraId]);

  const needsPlan = open && !checkingExisting && !status;
  useEffect(() => {
    if (!needsPlan) return;
    let cancelled = false;
    setPlanLoading(true);
    setPlanError(null);
    infrastructureOpsApi.getNukePlan(infraId, retainSnapshots)
      .then((p) => { if (!cancelled) setPlan(p); })
      .catch((error: unknown) => {
        if (cancelled) return;
        const err = error as { response?: { data?: { error?: string } } };
        setPlan(null);
        setPlanError(err.response?.data?.error || 'Could not load what would be deleted. Try again in a moment.');
      })
      .finally(() => { if (!cancelled) setPlanLoading(false); });
    return () => { cancelled = true; };
  }, [needsPlan, infraId, retainSnapshots]);

  const running = status?.status === 'PENDING' || status?.status === 'RUNNING';
  const awaitingReport = reportIssued && !status?.report?.certificate?.customer_verify?.ok;
  useEffect(() => {
    if (!open || !(running || awaitingReport)) return;
    const interval = setInterval(poll, POLL_MS);
    return () => clearInterval(interval);
  }, [open, running, awaitingReport, poll]);

  const outcome = status?.status === 'COMPLETED' || status?.status === 'FAILED' ? status.status : null;
  useEffect(() => {
    if (outcome) resultRef.current?.focus();
  }, [outcome]);

  const start = async () => {
    setStarting(true);
    try {
      const keep = status?.options?.retain_snapshots ?? retainSnapshots;
      setStatus(await infrastructureApi.startNuke(infraId, infraName, keep));
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Could not start the deletion');
    } finally {
      setStarting(false);
    }
  };

  const close = () => {
    const completed = status?.status === 'COMPLETED';
    onOpenChange(false);
    if (completed) onNuked();
  };

  const nameMatches = confirmText === infraName;
  const certificate = status?.report?.certificate;
  const failed = status?.status === 'FAILED';
  const refreshNeeded = status?.steps.some((s) => s.status === 'policy_refresh_required') ?? false;
  const customerStep = status?.steps.find((s) => s.status === 'customer_action_required');
  const stillBilling = status?.leftovers.reduce((sum, r) => sum + (r.usd_per_day ?? 0), 0) ?? 0;
  const manualPlanItems = plan?.resources.filter((r) => r.status === 'manual') ?? [];
  const certificateManual = certificate ? [...certificate.manual, ...certificate.retained.filter((r) => r.manual_commands.length > 0)] : [];

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) { if (!running) close(); return; } onOpenChange(o); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-base font-semibold">
            <Trash2 className="size-4 text-destructive" aria-hidden="true" /> Delete everything
          </DialogTitle>
          <DialogDescription className="sr-only">
            Remove this infrastructure and everything Launchpad created in your cloud account.
          </DialogDescription>
        </DialogHeader>

        {checkingExisting && !status && (
          <div role="status" className="flex items-center justify-center gap-2 py-6 text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            <p className="text-xs">Checking for an existing run…</p>
          </div>
        )}

        {!status && !checkingExisting && (
          <div className="space-y-4">
            <Notice tone="destructive" title="This cannot be undone">
              Every application, database, domain, certificate and log on this infrastructure is removed, whether or not apps still exist.
            </Notice>

            <div aria-busy={planLoading} className="space-y-3">
              <h3 className="text-sm font-medium text-foreground">What will be deleted</h3>
              {planLoading && !plan && (
                <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Loader2 className="size-3.5 animate-spin" aria-hidden="true" /> Checking your account…
                </p>
              )}
              {planError && <Notice tone="warning" title="Cannot delete yet">{planError}</Notice>}
              {plan && (
                <>
                  <p className="tabular text-xs text-muted-foreground">
                    {plan.estimate
                      ? <>Currently costing about {usd(plan.estimate.usd_per_day)}: an estimate at list prices for {plan.estimate.items.map((i) => i.label.toLowerCase()).join(', ')}.</>
                      : <>Currently costing {usd(plan.usd_per_day)}.</>}
                  </p>
                  <ResourceGroups resources={plan.resources} />
                  {plan.shared_with.length > 0 && (
                    <Notice tone="info" title="Shared access stays">
                      The shared state and access are also used by {plan.shared_with.join(', ')}, so they are kept for those infrastructures.
                    </Notice>
                  )}
                  {manualPlanItems.length > 0 && (
                    <Notice tone="warning" title="Some items need you">
                      Launchpad cannot remove these itself. After the run you get the commands and links:
                      <ul className="mt-1 list-disc pl-4">
                        {manualPlanItems.map((r, i) => (
                          <li key={`${r.kind}:${r.id}:${i}`} className="break-all">
                            {r.kind} {r.name || r.id}
                            {r.link && (
                              <>
                                {' '}
                                <a href={r.link} target="_blank" rel="noopener noreferrer" className="text-brand underline underline-offset-2">
                                  Open
                                </a>
                              </>
                            )}
                          </li>
                        ))}
                      </ul>
                    </Notice>
                  )}
                </>
              )}
              <div className="flex items-start gap-2">
                <input
                  id="nuke-retain"
                  type="checkbox"
                  checked={retainSnapshots}
                  onChange={(e) => setRetainSnapshots(e.target.checked)}
                  className="mt-0.5 size-4 accent-[var(--brand)]"
                />
                <Label htmlFor="nuke-retain" className="text-xs font-normal text-foreground">
                  Keep database snapshots (they keep billing)
                </Label>
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="nuke-confirm" className="text-xs text-muted-foreground">
                Type <span className="font-mono text-foreground">{infraName}</span> to confirm
              </Label>
              <Input
                id="nuke-confirm"
                value={confirmText}
                onChange={(e) => setConfirmText(e.target.value)}
                autoComplete="off"
                placeholder={infraName}
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
              <Button variant="destructive" onClick={start} disabled={!nameMatches || starting || !plan}>
                {starting ? 'Starting…' : 'Delete everything'}
              </Button>
            </div>
          </div>
        )}

        {status && (
          <div className="space-y-4">
            {!outcome && (
              <>
                <ProgressSteps label="Deletion progress" steps={phaseSteps(status)} startedAt={status.started_at} />
                <p role="status" aria-live="polite" className="sr-only">
                  {PHASES.find((p) => p.phase === status.phase)?.label ?? 'Starting'}
                </p>
              </>
            )}

            {status.status === 'COMPLETED' && certificate && (
              <section aria-label="Deletion certificate" className="space-y-3 rounded-lg border border-success/30 bg-success-soft p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Check className="size-4 text-success" aria-hidden="true" />
                  <h3 ref={resultRef} tabIndex={-1} className="text-sm font-semibold text-foreground outline-none">
                    {certificate.nothing_billable_left ? 'Nothing left' : 'Deleted, with items remaining'}
                  </h3>
                  {certificate.simulated && <Badge variant="outline">Simulated</Badge>}
                </div>
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
                  <dt className="text-muted-foreground">Account</dt><dd className="break-all text-foreground">{certificate.account}</dd>
                  <dt className="text-muted-foreground">Region</dt><dd className="text-foreground">{certificate.region}</dd>
                  <dt className="text-muted-foreground">Issued</dt><dd className="text-foreground">{new Date(certificate.issued_at).toLocaleString()}</dd>
                  <dt className="text-muted-foreground">Deleted</dt><dd className="tabular text-foreground">{certificate.deleted} resources</dd>
                  <dt className="text-muted-foreground">Still billing</dt><dd className="tabular text-foreground">{usd(certificate.usd_per_day_remaining)}</dd>
                  <dt className="text-muted-foreground">Launchpad access</dt><dd className="text-foreground">{certificate.access_removed ? 'Removed' : 'Still present'}</dd>
                </dl>
                {certificate.checked_scopes.length > 0 && (
                  <div className="text-xs">
                    <p className="text-muted-foreground">Checked</p>
                    <ul className="list-disc pl-4 text-foreground">
                      {certificate.checked_scopes.map((s) => <li key={s} className="break-all">{s}</li>)}
                    </ul>
                  </div>
                )}
                {certificate.retained.length > 0 && (
                  <div className="text-xs">
                    <p className="text-muted-foreground">Kept on request</p>
                    <ul className="list-disc pl-4 text-foreground">
                      {certificate.retained.map((r, i) => (
                        <li key={`${r.kind}:${r.id}:${i}`} className="break-all">{r.kind} {r.name || r.id}, {usd(r.usd_per_day)}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>
            )}

            {status.status === 'COMPLETED' && !certificate && (
              <Notice tone="success" title="Everything removed">This infrastructure is gone.</Notice>
            )}

            {certificate && (!certificate.access_removed || certificateManual.length > 0) && (
              <Notice tone="warning" title="A few things need you">
                Launchpad could not remove these. Run the commands below in your own account.
              </Notice>
            )}
            {certificateManual.length > 0 && <ManualItems resources={certificateManual} />}
            {status.status === 'COMPLETED' && certificate && (!certificate.access_removed || certificateManual.length > 0 || certificate.customer_verify) && (
              <NukeCustomerRun infraId={infraId} customerVerify={certificate.customer_verify} onIssued={() => setReportIssued(true)} />
            )}

            {failed && (
              <div className="space-y-3">
                <h3 ref={resultRef} tabIndex={-1} className="flex items-center gap-2 text-sm font-semibold text-foreground outline-none">
                  <CircleAlert className="size-4 text-destructive" aria-hidden="true" /> Deletion stopped
                </h3>
                <Notice tone="destructive" title={`${status.leftovers.length} resource${status.leftovers.length === 1 ? '' : 's'} still present`}>
                  <span className="tabular">Still costing {usd(stillBilling)}.</span> Retry resumes where it stopped, or remove them yourself below.
                </Notice>
                {customerStep && (
                  <Notice tone="warning" title="Launchpad can no longer reach this account">
                    {typeof customerStep.detail === 'string'
                      ? customerStep.detail
                      : 'Run the removal script for this provider in your own account to finish, then retry.'}
                  </Notice>
                )}
                {refreshNeeded && (
                  <Notice tone="warning" title="Refresh policy first">
                    Launchpad lacks a permission it needs. Run the Refresh policy snippet from this infrastructure&rsquo;s settings, then retry.
                  </Notice>
                )}
                {status.steps.filter((s) => s.status === 'failed' && typeof s.detail === 'string').map((s) => (
                  <p key={s.key} className="break-words text-xs text-destructive">{s.label}: {s.detail as string}</p>
                ))}
                <ManualItems resources={status.leftovers} />
              </div>
            )}

            {!outcome && status.resources.length > 0 && (
              <div aria-live="polite">
                <ResourceGroups resources={status.resources} />
              </div>
            )}

            <div className="flex justify-end gap-2">
              {!running && (
                <Button variant="outline" onClick={close}>{status.status === 'COMPLETED' ? 'Close' : 'Cancel'}</Button>
              )}
              {failed && (
                <Button variant="destructive" onClick={start} disabled={starting}>
                  {starting ? 'Retrying…' : 'Retry'}
                </Button>
              )}
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
