'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { Plus, Rocket, Server } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import { PageHeader } from '@/components/layout/page-header';
import { ProviderMark } from '@/components/provider-mark';
import { FirstRunChecklist } from '@/components/first-run/first-run-checklist';
import { firstRunStep } from '@/lib/first-run';
import { providerOf, provisionMinutes } from '@/lib/cloud-providers';
import { useAuthStore } from '@/lib/store/auth';
import { useOrgRole } from '@/lib/use-org-role';
import { useProviders } from '@/lib/use-providers';
import { AddInfraCard, InfraCard, InfraCardSkeleton } from './_components/infra-card';
import { AttentionList, attentionItems } from './_components/attention-list';
import { RecentDeployments } from './_components/recent-deployments';
import { StillRunning } from './_components/still-running';
import { QuickActions, buildQuickActions } from './_components/quick-actions';
import { YourCloudPanel } from './_components/your-cloud-panel';
import { useOverviewData } from './_lib/use-overview-data';

function dismissKey(orgId: string | undefined) {
  return `launchpad.first-run.dismissed.${orgId ?? 'personal'}`;
}

function useFirstRunDismissed(orgId: string | undefined): [boolean, () => void] {
  const [dismissed, setDismissed] = useState(false);
  useEffect(() => {
    try {
      setDismissed(localStorage.getItem(dismissKey(orgId)) === '1');
    } catch {
      setDismissed(false);
    }
  }, [orgId]);
  const dismiss = useCallback(() => {
    setDismissed(true);
    try {
      localStorage.setItem(dismissKey(orgId), '1');
    } catch {}
  }, [orgId]);
  return [dismissed, dismiss];
}

function Stat({ label, value, unit, extra }: { label: string; value: number | null; unit?: string; extra?: React.ReactNode }) {
  return (
    <div className="bg-card px-4 py-3.5">
      <p className="text-xs text-muted-foreground">{label}</p>
      {value === null ? (
        <div className="mt-1 flex h-8 items-center">
          <Skeleton className="h-6 w-10" />
        </div>
      ) : (
        <div className="mt-1 flex items-center justify-between gap-2">
          <p className="font-display text-2xl font-semibold tabular-nums tracking-tight text-foreground">
            {value}
            {unit && <span className="ml-1 text-xs font-normal text-muted-foreground">{unit}</span>}
          </p>
          {extra}
        </div>
      )}
    </div>
  );
}

function Panel({ title, id, action, children }: { title: string; id: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <h2 id={id} className="text-sm font-medium text-foreground">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

export default function DashboardPage() {
  const user = useAuthStore((s) => s.user);
  const orgRole = useOrgRole();
  const canListDeployments = orgRole.allow('rollback', user?.role === 'super_admin' || user?.role === 'admin');
  const { state, infrastructures, apps, activity, retry } = useOverviewData(canListDeployments);
  const { providers } = useProviders();

  const canCreateInfra = orgRole.allow('create_infrastructure', user?.role === 'super_admin');
  const canDeploy = orgRole.allow('deploy', true);
  const membersHref = orgRole.enabled && orgRole.org ? `/dashboard/organizations/${orgRole.org.id}/members` : undefined;
  const [dismissed, dismiss] = useFirstRunDismissed(orgRole.org?.id);

  const count = infrastructures.length;
  const active = infrastructures.filter((i) => i.status === 'ACTIVE').length;
  const liveApps = apps?.filter((a) => a.status === 'ACTIVE' && !a.is_sleeping).length ?? null;
  const totalCpu = infrastructures.reduce((s, i) => s + Number(i.max_cpu || 0), 0);
  const appsByInfra = apps ? Map.groupBy(apps, (a) => a.infrastructure_id) : null;
  const cloudsInUse = [...new Set(infrastructures.map(providerOf))];
  const firstName = user?.user_name?.split(' ')[0];
  const attention = state === 'ready' ? attentionItems(infrastructures, apps) : [];
  const cloudList = providers.filter((p) => p.available).map((p) => p.label).join(', ');

  // The first-run checklist owns the top of the page until the first application is live and the
  // viewer dismisses it. While apps are still loading for an active infrastructure the slot is
  // undecided; it keeps its height so nothing jumps when the answer arrives.
  const firstRun =
    state === 'ready'
      ? firstRunStep({ infrastructures, apps, canCreateInfra, canDeploy, membersHref, dismissed, provisionMinutes })
      : null;
  const firstRunUndecided = state === 'ready' && apps === null && active > 0 && !dismissed;
  const guided = firstRun !== null || firstRunUndecided;

  const quickActions = buildQuickActions({
    canDeploy: canDeploy && active > 0,
    canCreateInfra,
    membersHref,
  });

  const headerActions =
    state === 'ready' && count > 0 ? (
      <>
        {canDeploy && active > 0 && (
          <Link href="/dashboard/applications/new" className={buttonVariants({ variant: firstRun?.key === 'deploy' ? 'default' : 'outline' })}>
            <Rocket className="size-4" />
            Deploy
          </Link>
        )}
        {canCreateInfra && (
          <Link href="/dashboard/infrastructures/new" className={buttonVariants({ variant: guided && firstRun?.key !== 'connect' ? 'outline' : 'default' })}>
            <Plus className="size-4" />
            Add infrastructure
          </Link>
        )}
      </>
    ) : undefined;

  const greeting = firstRun && firstRun.stage < 3 ? 'Welcome' : 'Welcome back';

  return (
    <div>
      <PageHeader
        title={firstName ? `${greeting}, ${firstName}` : 'Overview'}
        description={
          count > 0
            ? `${count} infrastructure${count === 1 ? '' : 's'} across ${cloudsInUse.length} cloud${cloudsInUse.length === 1 ? '' : 's'}, and what is running on them.`
            : 'Your clouds and what is running in them.'
        }
        actions={headerActions}
      />

      {state === 'failed' ? (
        <EmptyState
          icon={Server}
          title="Could not load your cloud accounts"
          description="Check your connection and try again."
          action={<Button variant="outline" onClick={retry}>Try again</Button>}
        />
      ) : state === 'loading' ? (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-[repeat(2,minmax(0,1fr))]" role="status" aria-busy="true" aria-label="Loading infrastructure">
          {Array.from({ length: 3 }).map((_, i) => (
            <InfraCardSkeleton key={i} />
          ))}
        </div>
      ) : count === 0 && !firstRun ? (
        <EmptyState
          icon={Server}
          title="No infrastructure shared with you yet"
          description="An owner or admin needs to give you access. Once they do, it shows up here."
        />
      ) : (
        <div className="space-y-6">
          {firstRun ? (
            <FirstRunChecklist step={firstRun} onDismiss={dismiss} />
          ) : firstRunUndecided ? (
            <div role="status" aria-busy="true" aria-label="Checking what to do next" className="rounded-lg border border-border bg-card p-4">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="mt-5 h-5 w-full" />
              <Skeleton className="mt-5 h-6 w-72 max-w-full" />
              <Skeleton className="mt-2 h-4 w-96 max-w-full" />
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border lg:grid-cols-4">
              <Stat
                label="Infrastructures"
                value={count}
                extra={
                  <span role="img" className="flex gap-1" aria-label={`Clouds: ${cloudsInUse.join(', ')}`}>
                    {cloudsInUse.map((p) => (
                      <ProviderMark key={p} provider={p} size={18} />
                    ))}
                  </span>
                }
              />
              <Stat label="Active" value={active} unit={`of ${count}`} />
              <Stat label="Running apps" value={liveApps} unit={apps ? `of ${apps.length}` : undefined} />
              <Stat label="Compute limit" value={totalCpu} unit="vCPU" />
            </div>
          )}

          {attention.length > 0 && <AttentionList items={attention} />}

          {count > 0 && (
            <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
              <section aria-labelledby="infra-title" className="min-w-0">
                <div className="mb-3 flex items-center justify-between">
                  <h2 id="infra-title" className="text-sm font-medium text-foreground">Infrastructure</h2>
                  <Link href="/dashboard/infrastructures" className="rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground">
                    View all
                  </Link>
                </div>
                <ul className="stagger grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-[repeat(2,minmax(0,1fr))]">
                  {infrastructures.map((infra, i) => (
                    <li key={infra.id} style={{ '--i': i } as React.CSSProperties} className="grid min-w-0 grid-cols-[minmax(0,1fr)]">
                      <InfraCard infra={infra} appCount={appsByInfra ? (appsByInfra.get(infra.id)?.length ?? 0) : null} />
                    </li>
                  ))}
                  {canCreateInfra && (
                    <li style={{ '--i': count } as React.CSSProperties} className="grid min-w-0 grid-cols-[minmax(0,1fr)]">
                      <AddInfraCard clouds={cloudList} />
                    </li>
                  )}
                </ul>
              </section>

              <div className="min-w-0 space-y-6">
                <Panel title="Still running" id="running-title">
                  <StillRunning />
                </Panel>
                <YourCloudPanel infrastructures={infrastructures} />
                {canListDeployments && (
                  <Panel
                    title="Recent deployments"
                    id="activity-title"
                    action={
                      <Link href="/dashboard/applications" className="rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground">
                        All apps
                      </Link>
                    }
                  >
                    <RecentDeployments activity={activity} infrastructures={infrastructures} />
                  </Panel>
                )}
                {!guided && (
                  <Panel title="Quick actions" id="actions-title">
                    <QuickActions actions={quickActions} />
                  </Panel>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
