'use client';

import { useEffect, useState } from 'react';
import { applicationApi } from '@/lib/api/applications';
import { formatDuration, formatRunTime, runsView, runStatusLabel, type RunsView } from '@/lib/jobs';
import type { Application } from '@/types/application';
import { Panel } from './panel';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[8rem_minmax(0,1fr)] items-baseline gap-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm">{children}</dd>
    </div>
  );
}

function RunsTable({ view, timezone }: { view: RunsView; timezone: string }) {
  if (view.state === 'unsupported') return <p className="text-xs text-muted-foreground">{view.note}</p>;
  if (view.state === 'empty') return <p className="text-xs text-muted-foreground">No runs yet.</p>;
  return (
    <table className="w-full text-left text-xs">
      <caption className="sr-only">Recent runs</caption>
      <thead className="text-muted-foreground">
        <tr>
          <th scope="col" className="py-1 pr-3 font-normal">Started</th>
          <th scope="col" className="py-1 pr-3 font-normal">Duration</th>
          <th scope="col" className="py-1 font-normal">Exit status</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {view.runs.map((run) => (
          <tr key={run.started_at}>
            <td className="data py-1.5 pr-3">{formatRunTime(run.started_at, timezone)}</td>
            <td className="data py-1.5 pr-3">{formatDuration(run.duration_seconds)}</td>
            <td className={`py-1.5 ${run.status === 'failed' ? 'text-destructive' : 'text-foreground'}`}>{runStatusLabel(run.status, run.exit_code)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function CronRuns({ appId, timezone, refreshKey }: { appId: string; timezone: string; refreshKey: string }) {
  const [view, setView] = useState<RunsView | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    applicationApi
      .runs(appId, 10)
      .then((r) => {
        if (!live) return;
        setView(runsView(r));
        setFailed(false);
      })
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [appId, refreshKey]);
  if (failed) return <p className="text-xs text-muted-foreground">Could not load recent runs. Check the logs below.</p>;
  if (!view) return <p className="text-xs text-muted-foreground">Loading runs…</p>;
  return <RunsTable view={view} timezone={timezone} />;
}

export function JobPanel({ app }: { app: Application }) {
  const job = app.job;
  const timezone = job?.timezone || 'UTC';
  return (
    <div className="space-y-4">
      <Panel title={job ? 'Schedule' : 'Background worker'}>
        <dl className="space-y-2.5">
          {app.start_command && <Row label="Start command"><span className="data">{app.start_command}</span></Row>}
          {job && (
            <>
              <Row label="Schedule">
                <span className="data">{job.schedule}</span>
                {job.description && <span className="text-muted-foreground"> ({job.description})</span>}
              </Row>
              <Row label="Time zone"><span className="data">{timezone}</span></Row>
              <Row label="Next run">
                {app.is_sleeping ? 'Paused while the app sleeps' : job.next_runs[0] ? <span className="data">{formatRunTime(job.next_runs[0], timezone)}</span> : '-'}
              </Row>
              <Row label="Overlap">{job.concurrency_policy === 'forbid' ? 'Skip the new run' : 'Replace the running one'}</Row>
              <Row label="Time limit">
                <span className="data">{formatDuration(job.timeout_seconds)}</span>
                {!job.enforces.timeout && <span className="text-muted-foreground"> (Not enforced on this target)</span>}
              </Row>
              <Row label="Retries">
                <span className="data">{job.retries}</span>
                {!job.enforces.retries && <span className="text-muted-foreground"> (Not enforced on this target)</span>}
              </Row>
            </>
          )}
        </dl>
        {!job && <p className="text-xs text-muted-foreground">Runs all the time with no URL. It is restarted if it stops; output is in the logs below.</p>}
      </Panel>
      {job && (
        <Panel title="Recent runs">
          <CronRuns appId={app.id} timezone={timezone} refreshKey={app.updated_at} />
        </Panel>
      )}
    </div>
  );
}
