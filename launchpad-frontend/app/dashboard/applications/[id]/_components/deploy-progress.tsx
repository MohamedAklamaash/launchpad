'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Check, ExternalLink, X } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button-variants';
import { ProgressSteps } from '@/components/ui/progress-steps';
import { Notice } from '@/components/ui/notice';
import { CopyButton } from '@/components/landing/copy-button';
import { BuildLogs } from '@/components/build-logs';
import { adapterFor } from '@/lib/providers';
import { urlSourceLabel } from '@/lib/cloud-providers';
import { useLocalFlag } from '@/lib/local-flag';
import { applicationApi } from '@/lib/api/applications';
import type { Application, Deployment } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';
import { deployTimeline } from '../_lib/deploy-timeline';
import { IN_PROGRESS_BUILD_STATUSES, POLLING_STATUSES } from '../_lib/constants';
import { ErrorBanner } from './app-banners';
import { UrlRow } from './url-row';

interface Props {
  app: Application;
  appId: string;
  infra: Infrastructure | null;
  canSeeLogs: boolean;
  canRetry: boolean;
  retrying: boolean;
  onRetry: () => void;
  placeholderUrls: boolean;
}

function liveUrl(app: Application): string | null {
  if (app.kind && app.kind !== 'web') return null;
  return app.deployment_url || app.host_url;
}

/** The build log of the newest failed deploy, opened at its first error line. */
function FailedBuildLog({ appId, refreshKey }: { appId: string; refreshKey: string }) {
  const [deployment, setDeployment] = useState<Deployment | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    applicationApi
      .listDeployments(appId)
      .then((list) => live && setDeployment(list.find((d) => d.status === 'FAILED') ?? null))
      .catch(() => live && setDeployment(null));
    return () => {
      live = false;
    };
  }, [appId, refreshKey]);
  if (!deployment) return null;
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        <span className="font-medium text-foreground">What went wrong: </span>
        the build log of the failed deploy, opened at the first error line.
      </p>
      <BuildLogs appId={appId} deploymentId={deployment.id} focusFirstError />
    </div>
  );
}

/**
 * The top of the application page while something is happening to it: the deploy progress with
 * its log, a failure with the next step and the log at the error, and, the first time the app
 * goes live, the URL with copy and open and the two next steps.
 */
export function DeployProgress({ app, appId, infra, canSeeLogs, canRetry, retrying, onRetry, placeholderUrls }: Props) {
  const inFlight = POLLING_STATUSES.includes(app.status) && !app.is_sleeping;
  const [seen, setSeen] = useLocalFlag(`launchpad.app-live-seen.${appId}`);
  const url = liveUrl(app);
  const live = app.status === 'ACTIVE' && !app.is_sleeping && !!url;
  const showSuccess = live && !seen && !app.infrastructure_exited;

  return (
    <>
      {inFlight && (
        <ProgressSteps
          steps={deployTimeline(app.status) ?? []}
          label="Deploy progress"
          startedAt={app.updated_at}
          etaMinutes={infra && !infra.is_mock ? adapterFor(infra.cloud_provider).buildMinutes : null}
          note="Safe to leave this page; it keeps updating."
        />
      )}
      {inFlight && canSeeLogs && IN_PROGRESS_BUILD_STATUSES.includes(app.status) && <BuildLogs appId={appId} />}

      {app.error_message && (
        <>
          <ErrorBanner app={app} canRetry={canRetry} retrying={retrying} onRetry={onRetry} />
          {canSeeLogs && app.status === 'FAILED' && <FailedBuildLog appId={appId} refreshKey={app.updated_at} />}
        </>
      )}

      {showSuccess && (
        <Notice tone="success" title={`${app.name} is live`} action={
          <button
            type="button"
            onClick={() => setSeen(true)}
            className="inline-flex items-center gap-1 rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            <X className="size-3.5" aria-hidden="true" /> Got it
          </button>
        }>
          <p className="break-all font-mono text-xs text-foreground">{url}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {placeholderUrls ? (
              <span className="text-xs">Simulated infrastructure: this URL is a placeholder and will not open.</span>
            ) : (
              <a href={url!} target="_blank" rel="noopener noreferrer" className={buttonVariants({ size: 'sm' })}>
                Open <ExternalLink className="size-3.5" aria-hidden="true" />
              </a>
            )}
            <CopyButton text={url!} label="Copy URL" />
            <Link href="#auto-deploy" className={buttonVariants({ size: 'sm', variant: 'outline' })}>Deploy on every push</Link>
            <Link href="#custom-domains" className={buttonVariants({ size: 'sm', variant: 'outline' })}>Add a custom domain</Link>
          </div>
        </Notice>
      )}

      {(!app.kind || app.kind === 'web') && (app.host_url || app.deployment_url) && (
        <div className="overflow-hidden rounded-lg border border-border bg-card">
          <div className="divide-y divide-border">
            {app.host_url && <UrlRow label="Host URL" url={app.host_url} placeholder={placeholderUrls} />}
            {app.deployment_url && (
              <UrlRow
                label={`${app.host_url ? 'Path URL' : 'Live URL'}${infra ? ` · ${urlSourceLabel(infra.compute_type, app.deployment_url)}` : ''}`}
                url={app.deployment_url}
                placeholder={placeholderUrls}
              />
            )}
          </div>
          {placeholderUrls && (
            <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
              Simulated infrastructure: these URLs are placeholders and will not open. On a real infrastructure this is your app&apos;s HTTPS address.
            </p>
          )}
          {live && seen && !placeholderUrls && (
            <p className="flex items-center gap-1.5 border-t border-border px-4 py-2 text-xs text-muted-foreground">
              <Check className="size-3.5 text-success" aria-hidden="true" /> Live. Pushes to <span className="font-mono text-foreground">{app.branch}</span> redeploy it once the webhook is set up below.
            </p>
          )}
        </div>
      )}
    </>
  );
}
