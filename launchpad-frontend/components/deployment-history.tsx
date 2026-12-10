'use client';

import { useCallback, useEffect, useState } from 'react';
import { Check, History, RotateCcw, GitCommitHorizontal, Hammer, X } from 'lucide-react';
import { RelativeTime } from '@/components/ui/relative-time';
import { cn } from '@/lib/utils';
import { applicationApi } from '@/lib/api/applications';
import { Deployment } from '@/types/application';
import { RollbackDialog } from '@/components/rollback-dialog';
import { BuildLogs } from '@/components/build-logs';
import { Skeleton } from '@/components/ui/skeleton';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';

interface Props {
  appId: string;
  appStatus: string;
  refreshKey?: string;
  canRollback: boolean;
  canList: boolean;
  onRolledBack: () => void;
  onAccessChange?: (hasAccess: boolean) => void;
}

export function DeploymentHistory({ appId, appStatus, refreshKey, canRollback, canList, onRolledBack, onAccessChange }: Props) {
  const [deployments, setDeployments] = useState<Deployment[] | null>(null);
  const [target, setTarget] = useState<Deployment | null>(null);
  const [logsTarget, setLogsTarget] = useState<Deployment | null>(null);

  const refresh = useCallback(() => {
    applicationApi
      .listDeployments(appId)
      .then((data) => {
        setDeployments(data);
        onAccessChange?.(true);
      })
      .catch((e: unknown) => {
        const error = e as { response?: { data?: { error?: string } } };
        if (error.response) {
          setDeployments([]);
          onAccessChange?.(false);
        } else {
          setDeployments((prev) => prev ?? []);
        }
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [appId]);

  useEffect(() => {
    if (canList) refresh();
    else onAccessChange?.(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onAccessChange is a setter from the parent
  }, [refresh, appStatus, refreshKey, canList]);

  if (canList && deployments === null) {
    return (
      <div className="rounded-lg border border-border bg-card" role="status" aria-busy="true" aria-label="Loading deployment history">
        <div className="border-b border-border px-4 py-3"><Skeleton className="h-4 w-36" /></div>
        <div className="space-y-4 px-4 py-4">
          <Skeleton className="h-8 w-full" />
          <Skeleton className="h-8 w-full" />
        </div>
      </div>
    );
  }

  if (!canList || !deployments || deployments.length === 0) return null;

  const latestOk = deployments.find((d) => d.status === 'SUCCEEDED')?.id;
  const ACTION = 'flex shrink-0 items-center gap-1 rounded-md border border-transparent px-2 py-1 text-xs font-medium text-muted-foreground outline-none transition-colors hover:border-border hover:bg-surface-1 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60';

  return (
    <section aria-labelledby="deploy-history-title" className="overflow-hidden rounded-lg border border-border bg-card">
      <h2 id="deploy-history-title" className="flex items-center gap-1.5 border-b border-border px-4 py-2.5 text-sm font-medium text-foreground">
        <History className="size-3.5 text-muted-foreground" aria-hidden="true" /> Deployment history
        <span className="data tabular text-muted-foreground">{deployments.length}</span>
      </h2>
      <ol className="max-h-96 overflow-y-auto">
        {deployments.map((d, i) => {
          const ok = d.status === 'SUCCEEDED';
          return (
            <li key={d.id} className="relative flex items-start gap-3 px-4 py-3 hover:bg-surface-1/60">
              {i < deployments.length - 1 && (
                <span aria-hidden="true" className="absolute top-[2.125rem] bottom-[-0.75rem] left-[1.625rem] w-px bg-border" />
              )}
              <span
                className={cn(
                  'relative mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full',
                  ok ? 'bg-success/15 text-success' : 'bg-destructive/15 text-destructive',
                )}
              >
                {ok ? <Check className="size-3" strokeWidth={3} aria-label="Succeeded" /> : <X className="size-3" strokeWidth={3} aria-label="Failed" />}
              </span>
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm text-foreground">
                  <span className="font-medium">{d.triggered_by === 'ROLLBACK' ? 'Rollback' : 'Deploy'}</span>
                  {d.id === latestOk && (
                    <span className="rounded-sm border border-success/40 bg-success-soft px-1.5 py-px text-2xs leading-4 text-foreground">Current</span>
                  )}
                  <RelativeTime value={d.created_at} className="text-xs text-muted-foreground" />
                </p>
                <p className="mt-1 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                  <GitCommitHorizontal className="size-3 shrink-0" aria-hidden="true" />
                  <span className="data truncate rounded-sm border border-border bg-surface-1 px-1.5 py-px">{d.commit_sha ? d.commit_sha.slice(0, 7) : d.image_tag}</span>
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                {d.has_build_logs && (
                  <button onClick={() => setLogsTarget(d)} className={ACTION} title="View this build's logs">
                    <Hammer className="size-3" /> <span className="max-sm:sr-only">Build logs</span>
                  </button>
                )}
                {canRollback && d.id !== latestOk && (
                  d.rollback_addressable ? (
                    <button onClick={() => setTarget(d)} className={ACTION} title="Roll back to this deployment">
                      <RotateCcw className="size-3" /> <span className="max-sm:sr-only">Roll back</span>
                    </button>
                  ) : (
                    <button
                      disabled
                      className="flex shrink-0 cursor-not-allowed items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-faint opacity-60"
                      title="This deploy predates per-commit image tagging and can't be rolled back to"
                    >
                      <RotateCcw className="size-3" /> <span className="max-sm:sr-only">Roll back</span>
                    </button>
                  )
                )}
              </div>
            </li>
          );
        })}
      </ol>

      <RollbackDialog
        open={target !== null}
        onOpenChange={(o) => { if (!o) setTarget(null); }}
        appId={appId}
        deployment={target}
        onRolledBack={() => {
          refresh();
          onRolledBack();
        }}
      />

      <Dialog open={logsTarget !== null} onOpenChange={(o) => { if (!o) setLogsTarget(null); }}>
        <DialogContent className="sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle className="font-mono text-sm">{logsTarget?.image_tag}</DialogTitle>
          </DialogHeader>
          {logsTarget && <BuildLogs appId={appId} deploymentId={logsTarget.id} />}
        </DialogContent>
      </Dialog>
    </section>
  );
}
