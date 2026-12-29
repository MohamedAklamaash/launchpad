'use client';

import { Suspense, useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Boxes, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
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
import { infrastructureApi } from '@/lib/api/infrastructures';
import { adapterFor } from '@/lib/providers';
import { providerOf } from '@/lib/cloud-providers';
import { formatMonthly, inventorySentence } from '@/lib/inventory';
import { useAuthStore } from '@/lib/store/auth';
import { useOrgRole } from '@/lib/use-org-role';
import { INVENTORY_CATEGORIES } from '@/types/inventory';
import type { Finding, InventoryActionResult, InventoryCategory, InventoryItem } from '@/types/inventory';
import { useInfrastructureData } from '../_lib/use-infrastructure-data';
import { isCfnManaged } from '../_components/settings-permissions-group';
import { useInventory, PAGE_SIZE } from './_lib/use-inventory';
import type { InventoryFilters, InventoryView } from './_lib/use-inventory';
import { InventoryTable } from './_components/inventory-table';
import { InventoryFiltersBar, Pager, SectionTabs } from './_components/inventory-toolbar';
import { ResourceDrawer } from './_components/resource-drawer';
import { FindingsTab } from './_components/findings-tab';
import { TopologyView } from './_components/topology-view';
import {
  EmptySection,
  NoAccessNotice,
  ReadFailureNotice,
  SimulatedNotice,
  UnsupportedNotice,
  WhatLaunchpadReads,
} from './_components/inventory-notices';

function initialFilters(params: URLSearchParams): Partial<InventoryFilters> {
  const view = params.get('view');
  const category = params.get('category');
  const out: Partial<InventoryFilters> = {};
  if (view === 'findings' || view === 'topology') out.view = view;
  if (category && (INVENTORY_CATEGORIES as string[]).includes(category)) out.category = category as InventoryCategory;
  const flag = params.get('flag');
  if (flag) out.flag = flag;
  return out;
}

export default function YourCloudPage() {
  return (
    <Suspense>
      <YourCloud />
    </Suspense>
  );
}

function YourCloud() {
  const params = useParams();
  const searchParams = useSearchParams();
  const id = params.id as string;
  const user = useAuthStore((s) => s.user);
  const orgRole = useOrgRole();
  const { infra, loading: infraLoading } = useInfrastructureData(id);
  const { data, findings, loading, refreshing, error, refreshError, filters, setFilters, refresh, retry } = useInventory(id, initialFilters(searchParams));
  const [refreshPolicyOpen, setRefreshPolicyOpen] = useState(false);
  const [selected, setSelected] = useState<InventoryItem | null>(null);
  const [optimistic, setOptimistic] = useState<{ id: string; status: string } | null>(null);
  const [exporting, setExporting] = useState(false);

  // The URL mirrors the view, category and flag so Cmd-K and the Overview can deep-link here.
  useEffect(() => {
    const next = new URLSearchParams();
    if (filters.view !== 'inventory') next.set('view', filters.view);
    if (filters.view === 'inventory' && filters.category !== 'networks') next.set('category', filters.category);
    if (filters.flag) next.set('flag', filters.flag);
    const qs = next.toString();
    const target = `${window.location.pathname}${qs ? `?${qs}` : ''}`;
    if (target !== `${window.location.pathname}${window.location.search}`) window.history.replaceState(null, '', target);
  }, [filters.view, filters.category, filters.flag]);

  const isSuperAdmin = user?.role === 'super_admin';
  // The same gate the infrastructure page uses for Delete everything: owners and admins.
  const canManage = orgRole.allow('manage_infrastructure', isSuperAdmin && infra?.user_id === user?.id);
  const canRefreshPolicy = canManage;

  // The drawer shows the new state at once; the reload that follows replaces it with what the account says.
  const actionDone = useCallback(
    (result: InventoryActionResult, item: InventoryItem) => {
      if (result.action === 'delete') {
        setSelected(null);
      } else if (result.status) {
        setOptimistic({ id: item.id, status: result.status });
      }
      void retry().finally(() => setOptimistic(null));
    },
    [retry],
  );

  const showRelated = useCallback(
    (relatedId: string) => {
      setSelected(null);
      setFilters({ view: 'inventory', relatedTo: relatedId, category: filters.category, kind: null, flag: null, q: '' });
      if (data) {
        // Jump to the section that holds the most rows pointing at it, when it is not the current one.
        void infrastructureApi.getInventory(id, { relatedTo: relatedId, pageSize: 200, regions: filters.extraRegions }).then((all) => {
          if (!all) return;
          const counts = new Map<InventoryCategory, number>();
          for (const item of all.items) counts.set(item.category, (counts.get(item.category) ?? 0) + 1);
          const [best] = [...counts.entries()].sort((a, b) => b[1] - a[1]);
          if (best && best[0] !== filters.category) setFilters({ category: best[0], relatedTo: relatedId });
        });
      }
    },
    [data, filters.category, filters.extraRegions, id, setFilters],
  );

  const openFinding = useCallback(
    async (finding: Finding) => {
      const result = await infrastructureApi.getInventory(id, { category: finding.category, q: finding.item_id, pageSize: 5, regions: filters.extraRegions });
      const item = result?.items.find((i) => i.id === finding.item_id) ?? null;
      if (item) setSelected(item);
      else toast.error('That row is no longer in the cached inventory. Refresh and try again.');
    },
    [id, filters.extraRegions],
  );

  const exportRows = useCallback(
    async (format: 'csv' | 'json') => {
      setExporting(true);
      try {
        const { blob, filename } = await infrastructureApi.exportInventory(id, format, {
          category: filters.view === 'inventory' ? filters.category : null,
          region: filters.region,
          managed: filters.managed === 'all' ? null : filters.managed === 'managed',
          q: filters.q || null,
          kind: filters.kind,
          flag: filters.flag,
          relatedTo: filters.relatedTo,
          regions: filters.extraRegions,
        });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        toast.success(`Exported ${filename}`);
      } catch {
        toast.error('Could not export the inventory. Try again in a moment.');
      } finally {
        setExporting(false);
      }
    },
    [id, filters],
  );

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
  const fresh = selected ? (data?.items.find((i) => i.id === selected.id && i.kind === selected.kind) ?? selected) : null;
  const shown = fresh && optimistic?.id === fresh.id ? { ...fresh, status: optimistic.status } : fresh;
  const section = data?.sections.find((s) => s.category === filters.category) ?? null;
  const filtered = filters.q.trim() !== '' || filters.managed !== 'all' || filters.region !== null || filters.kind !== null || filters.flag !== null || filters.relatedTo !== null;
  const items = data?.items ?? [];
  const totalCost = data ? items.reduce((sum, item) => sum + (item.est_monthly_usd ?? 0), 0) : 0;
  const managedTotal = data ? items.filter((i) => i.launchpad_managed).length : 0;

  const description = data
    ? `What already exists in your ${adapter.accountNoun} ${infra.code}, read-only. ${inventorySentence(data.summary, data.regions_scanned)}${
        data.findings_summary.total > 0 ? ` ${data.findings_summary.total} findings, ${data.findings_summary.by_severity.high} high.` : ''
      }`
    : `What already exists in your ${adapter.accountNoun} ${infra.code}, read-only.`;

  const changeView = (patch: { view: InventoryView; category?: InventoryCategory }) =>
    setFilters({ view: patch.view, ...(patch.category ? { category: patch.category } : {}), relatedTo: null, kind: null });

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
              <SectionTabs inventory={data} view={filters.view} category={filters.category} onChange={changeView} />

              {filters.view === 'findings' && (
                <FindingsTab
                  data={findings}
                  loading={loading}
                  filters={filters}
                  onChange={setFilters}
                  consoleLabel={consoleLabel}
                  infraId={infra.id}
                  canTeardown={canManage}
                  onOpenItem={(f) => void openFinding(f)}
                />
              )}

              {filters.view === 'topology' && (
                <TopologyView infraId={infra.id} inventory={data} networkId={filters.network} onPickNetwork={(network) => setFilters({ network })} onSelect={setSelected} />
              )}

              {filters.view === 'inventory' && (
                <>
                  <InventoryFiltersBar inventory={data} filters={filters} onChange={setFilters} onExport={(format) => void exportRows(format)} exporting={exporting} />

                  {section?.unsupported && <UnsupportedNotice section={section} providerLabel={adapter.label} />}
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

                  {items.length === 0 && !loading && section && !section.denied && !section.unsupported ? (
                    <EmptySection
                      section={section}
                      regions={data.regions_scanned}
                      filtered={filtered}
                      onClearFilters={() => setFilters({ q: '', managed: 'all', region: null, kind: null, flag: null, relatedTo: null })}
                    />
                  ) : items.length > 0 || loading ? (
                    <>
                      <InventoryTable
                        items={items}
                        consoleLabel={consoleLabel}
                        loading={loading}
                        sort={filters.sort}
                        onSort={(sort) => setFilters({ sort })}
                        onSelect={setSelected}
                        selectedId={selected?.id}
                      />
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
                </>
              )}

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

      <ResourceDrawer
        item={shown}
        infraId={infra.id}
        consoleLabel={consoleLabel}
        canTeardown={canManage}
        actionCatalog={data?.action_catalog ?? []}
        canAct={data?.can_act ?? false}
        onRefreshPolicy={canRefreshPolicy && adapter.features.policyRefresh ? () => setRefreshPolicyOpen(true) : undefined}
        onActionDone={actionDone}
        onOpenChange={(open) => !open && setSelected(null)}
        onShowRelated={showRelated}
        onShowTopology={(network) => {
          setSelected(null);
          setFilters({ view: 'topology', network });
        }}
      />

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
