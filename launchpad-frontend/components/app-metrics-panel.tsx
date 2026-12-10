'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, AlertTriangle, RefreshCw } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { AppMetricsRange, AppMetricsResponse } from '@/types/application';
import { ComputeType } from '@/types/infrastructure';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { Button } from '@/components/ui/button';
import { AUTO_REFRESH_MS, RANGES } from '@/components/metrics-panel/constants';
import { describeError, MetricsError } from '@/components/metrics-panel/describe-error';
import { MetricsCharts } from '@/components/metrics-panel/metrics-charts';
import { MetricsStats } from '@/components/metrics-panel/metrics-stats';

interface Props {
  appId: string;
  infraId: string;
  computeType?: ComputeType;
  isMock?: boolean;
  cloudProvider?: string | null;
}

export function AppMetricsPanel({ appId, infraId, isMock, cloudProvider }: Props) {
  const [range, setRange] = useState<AppMetricsRange>('1h');
  const [data, setData] = useState<AppMetricsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<MetricsError | null>(null);
  const [refreshDialog, setRefreshDialog] = useState<{ open: boolean; deniedActions?: string[] }>({ open: false });
  const pauseAutoRefreshRef = useRef(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await applicationApi.metrics(appId, range);
      setData(resp);
      setError(null);
      pauseAutoRefreshRef.current = false;
    } catch (e: unknown) {
      const { error: err, deniedActions } = describeError(e);
      setError(err);
      pauseAutoRefreshRef.current = err.pauseAutoRefresh;
      if (err.kind === 'policy') {
        setRefreshDialog({ open: true, deniedActions });
      }
    } finally {
      setLoading(false);
    }
  }, [appId, range]);

  useEffect(() => {
    pauseAutoRefreshRef.current = false;
    load();
  }, [load]);

  useEffect(() => {
    const id = setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      if (pauseAutoRefreshRef.current) return;
      load();
    }, AUTO_REFRESH_MS);
    return () => clearInterval(id);
  }, [load]);


  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <Activity className="size-3.5 text-muted-foreground" />
          <h2 className="text-sm font-medium text-foreground">Metrics</h2>
          {data?.cached && <span className="font-mono text-xs text-muted-foreground">cached</span>}
          {isMock && (
            <span
              className="rounded-md border border-border px-1.5 py-0.5 text-xs text-muted-foreground"
              title="This is a mock infrastructure: these numbers are generated, not measured."
            >
              Sample data
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <div className="flex items-center rounded-lg border border-border p-0.5 gap-0.5">
            {RANGES.map((r) => (
              <button
                key={r.value}
                type="button"
                onClick={() => setRange(r.value)}
                className={`px-2.5 h-6 rounded-md text-xs font-medium transition-colors ${
                  range === r.value ? 'bg-surface-3 text-foreground' : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {r.label}
              </button>
            ))}
          </div>
          <Button
            size="sm"
            variant="outline"
            className="h-7 gap-1.5"
            aria-label="Refresh metrics"
            disabled={loading}
            onClick={() => {
              pauseAutoRefreshRef.current = false;
              load();
            }}
          >
            <RefreshCw className={`size-3 ${loading ? 'animate-spin' : ''}`} />
          </Button>
        </div>
      </div>

      {loading && !data && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mb-3">
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} className="h-16 rounded-lg bg-muted/80 animate-pulse" />
          ))}
        </div>
      )}

      {error && error.kind !== 'policy' && (
        <div
          className={`flex items-start gap-2.5 rounded-lg px-3 py-3 mb-3 ${
            error.kind === 'not_deployed'
              ? 'border border-border bg-surface-1'
              : 'border border-destructive/30 bg-destructive/10'
          }`}
        >
          {error.kind !== 'not_deployed' && <AlertTriangle className="size-3.5 text-destructive shrink-0 mt-0.5" />}
          <div className="flex-1">
            <p className={`text-xs ${error.kind === 'not_deployed' ? 'text-muted-foreground' : 'text-muted-foreground'}`}>
              {error.message}
            </p>
          </div>
          {error.kind !== 'not_deployed' && (
            <button
              onClick={() => {
                pauseAutoRefreshRef.current = false;
                load();
              }}
              className="text-xs font-medium text-muted-foreground hover:text-foreground transition-colors shrink-0"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {data && (
        <>
          <MetricsStats data={data} />

          <MetricsCharts data={data} range={range} />
        </>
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
