'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, AlertTriangle, RefreshCw } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { AppMetricsRange, AppMetricsResponse } from '@/types/application';
import { ComputeType } from '@/types/infrastructure';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { Button } from '@/components/ui/button';
import { Segmented } from '@/components/live-logs/segmented';
import { AUTO_REFRESH_MS, RANGES } from '@/components/metrics-panel/constants';
import { describeError, MetricsError } from '@/components/metrics-panel/describe-error';
import { LazyMetricsCharts } from '@/components/metrics-panel/lazy-metrics-charts';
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
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-border px-4 py-2.5">
        <div className="flex items-center gap-2">
          <Activity className="size-3.5 text-muted-foreground" />
          <h2 className="text-sm font-medium text-foreground">Metrics</h2>
          {data?.cached && <span className="data text-muted-foreground">cached</span>}
          {isMock && (
            <span
              className="rounded-sm border border-border bg-surface-1 px-1.5 py-0.5 text-2xs text-muted-foreground"
              title="This is a mock infrastructure: these numbers are generated, not measured."
            >
              Sample data
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Segmented<AppMetricsRange>
            label="Time range"
            options={RANGES}
            value={range}
            onChange={setRange}
          />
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

      <div className="p-4">
        {loading && !data && (
          <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-5" role="status" aria-busy="true" aria-label="Loading metrics">
            {Array.from({ length: 5 }).map((_, i) => (
              <div key={i} className="h-[4.25rem] animate-pulse rounded-md bg-muted/80" />
            ))}
          </div>
        )}

        {error && error.kind !== 'policy' && (
          <div
            className={`mb-3 flex items-start gap-2.5 rounded-md px-3 py-3 ${
              error.kind === 'not_deployed'
                ? 'border border-border bg-surface-1'
                : 'border border-destructive/30 bg-destructive-soft'
            }`}
          >
            {error.kind !== 'not_deployed' && <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-destructive" />}
            <div className="flex-1">
              <p className={`text-xs ${error.kind === 'not_deployed' ? 'text-muted-foreground' : 'text-foreground'}`}>
                {error.message}
              </p>
            </div>
            {error.kind !== 'not_deployed' && (
              <button
                onClick={() => {
                  pauseAutoRefreshRef.current = false;
                  load();
                }}
                className="shrink-0 rounded-sm text-xs font-medium text-foreground underline-offset-2 hover:underline"
              >
                Retry
              </button>
            )}
          </div>
        )}

        {data && (
          <>
            <MetricsStats data={data} />

            <LazyMetricsCharts data={data} range={range} />
          </>
        )}
      </div>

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
