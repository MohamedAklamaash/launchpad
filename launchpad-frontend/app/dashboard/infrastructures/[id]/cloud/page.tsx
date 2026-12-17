'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Boxes, RefreshCw } from 'lucide-react';
import { Breadcrumbs } from '@/components/ui/breadcrumbs';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { EmptyState } from '@/components/ui/empty-state';
import { ErrorState, Notice } from '@/components/ui/notice';
import { RelativeTime } from '@/components/ui/relative-time';
import { Skeleton } from '@/components/ui/skeleton';
import { PageHeader } from '@/components/layout/page-header';
import { InfraMeta } from '@/components/infra-meta';
import { ProviderMark } from '@/components/provider-mark';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { CfnRefreshDialog } from '@/components/cfn-refresh-dialog';
import { adapterFor } from '@/lib/providers';
import { providerOf } from '@/lib/cloud-providers';
import { formatMonthly } from '@/lib/inventory';
import { useAuthStore } from '@/lib/store/auth';
import { useOrgRole } from '@/lib/use-org-role';
import { useInfrastructureData } from '../_lib/use-infrastructure-data';
import { isCfnManaged } from '../_components/settings-permissions-group';
import { useInventory, PAGE_SIZE } from './_lib/use-inventory';
import { InventoryTable } from './_components/inventory-table';
import { InventoryFiltersBar, Pager, SectionTabs } from './_components/inventory-toolbar';
import {
  EmptySection,
  NoAccessNotice,
  ReadFailureNotice,
  SimulatedNotice,
  WhatLaunchpadReads,
} from './_components/inventory-notices';

export default function YourCloudPage() {
  const params = useParams();
  const id = params.id as string;
  const user = useAuthStore((s) => s.user);
  const orgRole = useOrgRole();
  const { infra, loading: infraLoading } = useInfrastructureData(id);
  const { data, loading, refreshing, error, refreshError, filters, setFilters, refresh, retry } = useInventory(id);
  const [refreshPolicyOpen, setRefreshPolicyOpen] = useState(false);

  const isSuperAdmin = user?.role === 'super_admin';
  const canRefreshPolicy = orgRole.allow('manage_infrastructure', isSuperAdmin && infra?.user_id === user?.id);

  if (infraLoading && !infra) {
    return (
      <div className="space-y-6" role="status" aria-busy="true" aria-label="Loading your cloud">
        <Skeleton className="h-4 w-56" />
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (!infra) {
    return (
      <EmptyState
        icon={Boxes}
        title="Infrastructure not found"
        description="It may have been deleted, or you may not have access to it."
        action={<Link href="/dashboard/infrastructures" className={buttonVariants({ variant: 'outline' })}>Back to infrastructure</Link>}
      />
    );
  }

  const provider = providerOf(infra);
  const adapter = adapterFor(provider);
  const consoleLabel = `${adapter.shortLabel} console`;
  const section = data?.sections.find((s) => s.category === filters.category) ?? null;
  const filtered = filters.q.trim() !== '' || filters.managed !== 'all' || filters.region !== null;
  const items = data?.items ?? [];
  const totalCost = data
    ? items.reduce((sum, item) => sum + (item.est_monthly_usd ?? 0), 0)
    : 0;
  const managedTotal = data ? items.filter((i) => i.launchpad_managed).length : 0;

  const description = data
    ? `What already exists in your ${adapter.accountNoun} ${infra.code}, read-only. ${data.summary.kubernetes + data.summary.containers} clusters, ${data.summary.databases} databases and ${data.summary.load_balancers} load balancers in ${data.regions_scanned.join(', ') || 'this account'}.`
    : `What already exists in your ${adapter.accountNoun} ${infra.code}, read-only.`;

  return (
    <div className="reveal space-y-6">
      <Breadcrumbs
        items={[
          { label: 'Infrastructure', href: '/dashboard/infrastructures' },
          { label: infra.name, href: `/dashboard/infrastructures/${infra.id}` },
          { label: 'Your cloud' },
        ]}
      />

      <PageHeader
        title="Your cloud"
        description={description}
        meta={
          <span className="inline-flex items-center gap-2">
            <ProviderMark provider={provider} size={16} />
            <InfraMeta infra={infra} />
          </span>
        }
        actions={
          <div className="flex items-center gap-3">
            {data && (
              <span className="text-xs text-muted-foreground">
                Read <RelativeTime value={data.fetched_at} />
                {data.cached ? ' (cached)' : ''}
              </span>
            )}
            <Button variant="outline" onClick={() => void refresh()} disabled={refreshing || !data}>
              <RefreshCw className={refreshing ? 'size-4 animate-spin' : 'size-4'} aria-hidden="true" />
              {refreshing ? 'Reading your account' : 'Refresh'}
            </Button>
          </div>
        }
      />

      {error ? (
        error.code === 'infrastructure_not_connected' ? (
          <EmptyState
            icon={Boxes}
            title="Connect this infrastructure first"
            description={`Launchpad lists what already exists in your ${adapter.accountNoun} once the onboarding command has run.`}
            action={<Link href={`/dashboard/infrastructures/${infra.id}`} className={buttonVariants({ variant: 'outline' })}>Back to the infrastructure</Link>}
          />
        ) : error.code === 'discovery_unavailable' ? (
          <EmptyState icon={Boxes} title={`Not available for ${adapter.label} yet`} description={error.message} />
        ) : (
          <ErrorState
            title="Could not read your account"
            reason={error.message}
            nextStep="Check the connection on the infrastructure page, then try again."
            code={error.code}
            action={
              <Button variant="outline" onClick={() => void retry()}>
                Try again
              </Button>
            }
          />
        )
      ) : (
        <>
          {refreshError && (
            <Notice tone={refreshError.code === 'refresh_too_soon' ? 'info' : 'warning'} title={refreshError.code === 'refresh_too_soon' ? 'Refreshed a moment ago' : 'Refresh failed'}>
              {refreshError.message}
              {refreshError.retryAfter ? ` You can refresh again in ${refreshError.retryAfter} seconds.` : ''}
            </Notice>
          )}
          {data?.simulated && <SimulatedNotice accountNoun={adapter.accountNoun} />}

          {data ? (
            <>
              <SectionTabs inventory={data} value={filters.category} onChange={(category) => setFilters({ category })} />
              <InventoryFiltersBar inventory={data} filters={filters} onChange={setFilters} />

              {section?.denied && (
                <NoAccessNotice
                  section={section}
                  principal={adapter.policy.principal}
                  policyNoun={adapter.policy.noun}
                  canRefreshPolicy={canRefreshPolicy && adapter.features.policyRefresh}
                  onRefreshPolicy={() => setRefreshPolicyOpen(true)}
                />
              )}
              {section && <ReadFailureNotice section={section} onRetry={() => void refresh()} />}
              {section?.truncated && (
                <Notice tone="info" title="Showing the first rows">
                  This section has more than Launchpad lists in one read. Narrow the search or the region to see the rest.
                </Notice>
              )}

              {items.length === 0 && !loading && section && !section.denied ? (
                <EmptySection
                  section={section}
                  regions={data.regions_scanned}
                  filtered={filtered}
                  onClearFilters={() => setFilters({ q: '', managed: 'all', region: null })}
                />
              ) : items.length > 0 || loading ? (
                <>
                  <InventoryTable items={items} consoleLabel={consoleLabel} loading={loading} />
                  <div className="flex flex-col gap-2 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
                    <span>
                      {data.page.total} {data.page.total === 1 ? 'row' : 'rows'}
                      {managedTotal > 0 ? `, ${managedTotal} managed by Launchpad` : ''}
                      {totalCost > 0 ? `, ${formatMonthly(totalCost)} in list prices for what is on this page` : ''}
                    </span>
                    <Pager page={data.page.number} total={data.page.total} size={PAGE_SIZE} onPage={(page) => setFilters({ page })} />
                  </div>
                </>
              ) : null}

              <WhatLaunchpadReads inventory={data} principal={adapter.policy.principal} />
            </>
          ) : (
            <div className="space-y-3" role="status" aria-busy="true" aria-label="Reading your account">
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-8 w-2/3" />
              <Skeleton className="h-64 w-full" />
            </div>
          )}
        </>
      )}

      {isCfnManaged(infra) ? (
        <CfnRefreshDialog open={refreshPolicyOpen} onOpenChange={setRefreshPolicyOpen} infraId={id} />
      ) : (
        <PolicyRefreshDialog
          open={refreshPolicyOpen}
          onOpenChange={setRefreshPolicyOpen}
          infraId={id}
          cloudProvider={infra.cloud_provider}
          deniedActions={data?.denied_actions}
        />
      )}
    </div>
  );
}
