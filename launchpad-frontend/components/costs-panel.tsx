'use client';

import { useCallback, useEffect, useState } from 'react';
import { ChevronDown, ChevronRight, CircleDollarSign, RefreshCw } from 'lucide-react';
import { adapterFor } from '@/lib/providers';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { AppCost, ComputeType, InfrastructureCosts } from '@/types/infrastructure';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { computeCosts, computeLabel } from '@/lib/cloud-providers';

const MONTH_OPTIONS = [1, 2, 3] as const;
const RETRY_DELAY_MS = 2000;

const fmt = (amount: number, currency: string) =>
  new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(amount);

function isTransient(error: unknown): boolean {
  const status = (error as { response?: { status?: number } })?.response?.status;
  return status === undefined || [502, 503, 504].includes(status);
}

function SourceBadge({ source }: { source: AppCost['source'] }) {
  if (source === 'actual') return null;
  const label = source === 'estimate' ? 'Estimate' : 'Mock';
  return (
    <span className="text-xs text-warning border border-warning/30 bg-warning/10 rounded px-1.5 py-0.5">
      {label}
    </span>
  );
}

function ActivationNote({ tagActivation, computeType }: { tagActivation: InfrastructureCosts['tag_activation']; computeType: ComputeType }) {
  if (computeCosts(computeType) === 'estimate') {
    return <p className="text-xs text-muted-foreground">Estimated at the default app size (0.25 vCPU, 0.5 GB) for new apps, or the machine type for a VM. {computeLabel(computeType)} costs can&apos;t be read per app from the provider&apos;s billing data directly.</p>;
  }
  if (tagActivation.activated === false) {
    return (
      <p className="text-xs text-warning">
        Cost allocation tags could not be activated automatically
        {tagActivation.reason === 'payer_account_required' ? ', this AWS account is an Organizations member; the payer account must activate them' : ''}.
        Until then, figures show account-wide totals only.
      </p>
    );
  }
  return null;
}

interface Props {
  infraId: string;
  connected: boolean;
  cloudProvider?: string | null;
}

export function CostsPanel({ infraId, connected, cloudProvider }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [months, setMonths] = useState<1 | 2 | 3>(1);
  const [data, setData] = useState<InfrastructureCosts | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notConnected, setNotConnected] = useState(false);
  const [refreshDialog, setRefreshDialog] = useState<{ open: boolean; deniedActions?: string[] }>({ open: false });

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setNotConnected(false);
    try {
      setData(await infrastructureApi.getCosts(infraId, months));
    } catch (err: unknown) {
      const e = err as { response?: { status?: number; data?: { error?: string; code?: string; denied_actions?: string[] } } };
      if (e.response?.status === 422 && e.response.data?.code === 'policy_refresh_required') {
        setRefreshDialog({ open: true, deniedActions: e.response.data.denied_actions });
        setError(`${adapterFor(cloudProvider).policy.principal} needs the cost permissions from a ${adapterFor(cloudProvider).policy.noun} refresh.`);
        return;
      }
      if (e.response?.status === 409 && e.response.data?.code === 'infrastructure_not_connected') {
        setNotConnected(true);
        return;
      }
      if (isTransient(err)) {
        await new Promise((r) => setTimeout(r, RETRY_DELAY_MS));
        try {
          setData(await infrastructureApi.getCosts(infraId, months));
          return;
        } catch (retryErr) {
          setError(isTransient(retryErr) ? 'Cost data is temporarily unavailable. It usually clears in a moment.' : e.response?.data?.error || 'Failed to load costs');
          return;
        }
      }
      setError(e.response?.data?.error || 'Failed to load costs');
    } finally {
      setLoading(false);
    }
  }, [infraId, months, cloudProvider]);

  useEffect(() => {
    if (expanded && connected) load();
  }, [expanded, connected, load]);

  const toggle = () => setExpanded((prev) => !prev);

  return (
    <div className="rounded-lg border border-border bg-card">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between rounded-lg px-4 py-3 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
      >
        <span className="flex items-center gap-2 text-sm font-medium text-foreground">
          <CircleDollarSign className="size-3.5 text-muted-foreground" /> Costs
        </span>
        {expanded ? <ChevronDown className="size-3.5 text-muted-foreground" /> : <ChevronRight className="size-3.5 text-muted-foreground" />}
      </button>

      {expanded && (
        <div className="border-t border-border px-4 py-3 space-y-3">
          {!connected || notConnected ? (
            <p className="text-xs text-muted-foreground">
              Costs show up once your {adapterFor(cloudProvider).accountNoun} is connected and provisioning has finished.
            </p>
          ) : (
            <>
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1">
                  {MONTH_OPTIONS.map((m) => (
                    <button
                      key={m}
                      onClick={() => setMonths(m)}
                      aria-pressed={months === m}
                      className={`rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                        months === m ? 'bg-muted text-foreground' : 'text-muted-foreground hover:text-foreground'
                      }`}
                    >
                      {m} {m === 1 ? 'month' : 'months'}
                    </button>
                  ))}
                </div>
                {data?.cached && (
                  <span className="text-xs text-muted-foreground">Cached, updates daily</span>
                )}
              </div>

              {loading && !data && (
                <div className="space-y-2">
                  <Skeleton className="h-3 w-2/3" />
                  <Skeleton className="h-3 w-1/2" />
                  <Skeleton className="h-3 w-3/4" />
                </div>
              )}

              {error && !refreshDialog.open && (
                <div className="space-y-2.5">
                  <p className="text-xs text-muted-foreground">{error}</p>
                  <Button variant="outline" size="sm" onClick={load} disabled={loading} className="gap-1.5">
                    <RefreshCw className={`size-3 ${loading ? 'animate-spin' : ''}`} /> Retry
                  </Button>
                </div>
              )}

              {data && (
                <>
                  <div className="space-y-2">
                    {data.apps.length === 0 && (
                      <p className="text-xs text-muted-foreground">No apps to attribute cost to yet.</p>
                    )}
                    {data.apps.map((app) => (
                      <div key={app.app} className="flex items-center justify-between text-sm">
                        <span className="flex items-center gap-2 min-w-0">
                          <span className="text-foreground truncate">{app.app}</span>
                          <SourceBadge source={app.source} />
                        </span>
                        <span className="font-mono text-foreground shrink-0">{fmt(app.amount_usd, data.currency)}</span>
                      </div>
                    ))}
                    <div className="flex items-center justify-between text-sm pt-2 border-t border-border">
                      <span className="flex items-center gap-2 text-muted-foreground">
                        Shared (load balancer / NAT / control plane)
                        <SourceBadge source={data.shared.source} />
                      </span>
                      <span className="font-mono text-muted-foreground shrink-0">{fmt(data.shared.amount_usd, data.currency)}</span>
                    </div>
                    {data.shared.note && <p className="text-xs text-muted-foreground/70">{data.shared.note}</p>}
                  </div>

                  <ActivationNote tagActivation={data.tag_activation} computeType={data.compute_type} />
                </>
              )}
            </>
          )}
        </div>
      )}

      <PolicyRefreshDialog
        open={refreshDialog.open}
        onOpenChange={(open) => setRefreshDialog({ open })}
        infraId={infraId}
        cloudProvider={cloudProvider}
        deniedActions={refreshDialog.deniedActions}
      />
    </div>
  );
}
