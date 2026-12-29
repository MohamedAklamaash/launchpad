'use client';

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { Plus, Rocket, Server } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { PageHeader } from '@/components/layout/page-header';
import { EmptyState } from '@/components/ui/empty-state';
import { STATUS_RANK, StatusBadge } from '@/components/ui/status-badge';
import { HealthBadge } from '@/components/health-badge';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { ProviderMark } from '@/components/provider-mark';
import {
  CELL,
  NoMatches,
  PlainHead,
  ROW,
  RowLink,
  StatusRail,
  FilterToggle,
  HEAD_ROW,
  SortableHead,
  TABLE_SHELL,
  TableSearch,
  TableSkeleton,
  useTableControls,
} from '@/components/ui/data-table';
import { applicationApi } from '@/lib/api/applications';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { computeLabel, computeSizing, providerOf } from '@/lib/cloud-providers';
import { useOrgRole } from '@/lib/use-org-role';
import type { ApplicationSummary } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';

const IN_FLIGHT = ['CREATED', 'BUILDING', 'PUSHING_IMAGE', 'DEPLOYING'];
const POLL_MS = 5000;
const ALL = 'all';

type Row = ApplicationSummary & { infra: Infrastructure };
type Key = 'name' | 'infra' | 'status';
type StatusFilter = 'all' | 'active' | 'building' | 'sleeping' | 'failed';

const STATUS_FILTERS: { id: StatusFilter; label: string; match: (s: string) => boolean }[] = [
  { id: 'all', label: 'All', match: () => true },
  { id: 'active', label: 'Active', match: (s) => s === 'ACTIVE' },
  { id: 'building', label: 'Building', match: (s) => IN_FLIGHT.includes(s) },
  { id: 'sleeping', label: 'Sleeping', match: (s) => s === 'SLEEPING' },
  { id: 'failed', label: 'Failed', match: (s) => s === 'FAILED' },
];

const COMPARE: Record<Key, (a: Row, b: Row) => number> = {
  name: (a, b) => a.name.localeCompare(b.name),
  infra: (a, b) => a.infra.name.localeCompare(b.infra.name) || a.name.localeCompare(b.name),
  status: (a, b) => (STATUS_RANK[a.status] ?? 99) - (STATUS_RANK[b.status] ?? 99) || a.name.localeCompare(b.name),
};

const searchText = (r: Row) => `${r.name} ${r.infra.name} ${r.status}`;

export default function ApplicationsPage() {
  return (
    <Suspense>
      <ApplicationsPageInner />
    </Suspense>
  );
}

function ApplicationsPageInner() {
  const orgRole = useOrgRole();
  const canDeploy = orgRole.allow('deploy', true);
  const canCreateInfra = orgRole.allow('create_infrastructure', true);
  const router = useRouter();
  const searchParams = useSearchParams();
  const infraFilter = searchParams.get('infra') || ALL;

  const [infrastructures, setInfrastructures] = useState<Infrastructure[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading');
  const [attempt, setAttempt] = useState(0);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const inFlight = useRef(false);

  const fetchAll = useCallback(async (): Promise<{ infras: Infrastructure[]; rows: Row[] }> => {
    const infras = await infrastructureApi.list();
    const lists = await Promise.all(
      infras.map((infra) =>
        applicationApi
          .list(infra.id)
          .then((apps) => apps.map((app) => ({ ...app, infra })))
          .catch(() => [] as Row[]),
      ),
    );
    return { infras, rows: lists.flat() };
  }, []);

  const apply = useCallback((data: { infras: Infrastructure[]; rows: Row[] }) => {
    setInfrastructures(data.infras);
    setRows(data.rows);
  }, []);

  useEffect(() => {
    let live = true;
    fetchAll()
      .then((data) => {
        if (!live) return;
        apply(data);
        setState('ready');
      })
      .catch((e: { response?: { data?: { error?: string } } }) => {
        if (!live) return;
        setState('failed');
        toast.error(e.response?.data?.error || 'Could not load applications', { id: 'apps-load' });
      });
    const interval = setInterval(() => {
      if (inFlight.current && !document.hidden) fetchAll().then((data) => live && apply(data)).catch(() => {});
    }, POLL_MS);
    return () => {
      live = false;
      clearInterval(interval);
    };
  }, [fetchAll, apply, attempt]);

  useEffect(() => {
    inFlight.current = rows.some((r) => IN_FLIGHT.includes(r.status));
  }, [rows]);

  const scoped = useMemo(() => {
    const match = STATUS_FILTERS.find((f) => f.id === statusFilter)!.match;
    return rows.filter((r) => (infraFilter === ALL || r.infra.id === infraFilter) && match(r.status));
  }, [rows, infraFilter, statusFilter]);

  const t = useTableControls<Row, Key>(scoped, { searchText, compare: COMPARE, initial: { key: 'name', dir: 'asc' } });

  const setInfraFilter = (id: string) => {
    router.replace(id === ALL ? '/dashboard/applications' : `/dashboard/applications?infra=${id}`);
  };
  const clearFilters = () => {
    t.setQuery('');
    setStatusFilter('all');
    setInfraFilter(ALL);
  };
  const retry = () => {
    setState('loading');
    setAttempt((n) => n + 1);
  };

  const counts = Object.fromEntries(
    STATUS_FILTERS.map((f) => [f.id, rows.filter((r) => (infraFilter === ALL || r.infra.id === infraFilter) && f.match(r.status)).length]),
  ) as Record<StatusFilter, number>;
  const hasReadyInfra = infrastructures.some((i) => i.status === 'ACTIVE');
  const deployHref = `/dashboard/applications/new${infraFilter !== ALL ? `?infra=${infraFilter}` : ''}`;
  const deployButton = (
    <Link href={deployHref} className={buttonVariants()}>
      <Plus className="size-4" />
      Deploy application
    </Link>
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title="Applications"
        description="Services running in your cloud accounts."
        actions={canDeploy && hasReadyInfra ? deployButton : undefined}
      />

      {state === 'failed' ? (
        <EmptyState
          icon={Rocket}
          title="Could not load applications"
          description="Check your connection and try again."
          action={<Button variant="outline" onClick={retry}>Try again</Button>}
        />
      ) : state === 'loading' ? (
        <TableSkeleton label="Loading applications" />
      ) : infrastructures.length === 0 ? (
        <EmptyState
          icon={Server}
          title="No infrastructure yet"
          description={
            canCreateInfra
              ? 'Applications run inside a cloud account you connect. Connect one first (one script, usually 5 to 10 minutes to provision), then deploy here.'
              : 'Applications deploy into a connected cloud account. An owner or admin needs to add one or give you access.'
          }
          action={
            canCreateInfra ? (
              <Link href="/dashboard/infrastructures/new" className={buttonVariants()}>
                <Plus className="size-4" />
                New infrastructure
              </Link>
            ) : undefined
          }
        />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={Rocket}
          title="No applications yet"
          description={
            canDeploy
              ? 'Pick a GitHub repository with a Dockerfile. Launchpad builds the image in your cloud account, pushes it to your registry and runs it behind an HTTPS URL. Every later push to the branch deploys on its own.'
              : 'Applications deployed to your infrastructure will show up here.'
          }
          action={canDeploy && hasReadyInfra ? deployButton : undefined}
        />
      ) : (
        <div className="space-y-3">
          <div className="flex flex-col gap-2 lg:flex-row lg:items-center">
            <TableSearch value={t.query} onChange={t.setQuery} label="Search applications" placeholder="Search apps" />
            <Select value={infraFilter} onValueChange={(v) => v && setInfraFilter(v)}>
              <SelectTrigger aria-label="Filter by infrastructure" className="w-full sm:w-56">
                <SelectValue>
                  {infraFilter === ALL ? 'All infrastructure' : infrastructures.find((i) => i.id === infraFilter)?.name}
                </SelectValue>
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>All infrastructure</SelectItem>
                {infrastructures.map((i) => (
                  <SelectItem key={i.id} value={i.id}>
                    <ProviderMark provider={providerOf(i)} size={14} />
                    {i.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <FilterToggle
              label="Filter by status"
              className="lg:ml-auto"
              value={statusFilter}
              onChange={(id) => setStatusFilter(id as typeof statusFilter)}
              options={STATUS_FILTERS.map((f) => ({ id: f.id, label: f.label, count: counts[f.id] }))}
            />
          </div>

          <div className={TABLE_SHELL}>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <caption className="sr-only">Applications, {t.visible.length} shown</caption>
                <thead className={HEAD_ROW}>
                  <tr>
                    <SortableHead label="Name" column="name" sort={t.sort} onSort={t.toggleSort} />
                    <SortableHead label="Infrastructure" column="infra" sort={t.sort} onSort={t.toggleSort} className="hidden md:table-cell" />
                    <SortableHead label="Status" column="status" sort={t.sort} onSort={t.toggleSort} className="hidden sm:table-cell" />
                    <PlainHead className="hidden lg:table-cell">Resources</PlainHead>
                  </tr>
                </thead>
                <tbody>
                  {t.visible.length === 0 ? (
                    <NoMatches colSpan={4} onClear={clearFilters} />
                  ) : (
                    t.visible.map((app) => (
                      <tr key={app.id} className={ROW}>
                        <td className={CELL}>
                          <StatusRail status={app.status} />
                          <div className="flex min-w-0 items-center gap-2">
                            <RowLink href={`/dashboard/applications/${app.id}`} className="truncate">
                              {app.name}
                            </RowLink>
                            <StatusBadge status={app.status} className="sm:hidden" />
                            <HealthBadge app={app} simulated={app.infra.is_mock} className="sm:hidden" />
                          </div>
                          <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground md:hidden">
                            <ProviderMark provider={providerOf(app.infra)} size={12} />
                            {app.infra.name}
                          </p>
                        </td>
                        <td className={`${CELL} hidden md:table-cell`}>
                          <span className="inline-flex items-center gap-2 text-sm text-foreground/90">
                            <ProviderMark provider={providerOf(app.infra)} size={16} />
                            {app.infra.name}
                            <span className="text-xs text-faint">{computeLabel(app.infra.compute_type)}</span>
                          </span>
                        </td>
                        <td className={`${CELL} hidden sm:table-cell`}>
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                            <StatusBadge status={app.status} />
                            <HealthBadge app={app} simulated={app.infra.is_mock} />
                          </div>
                        </td>
                        <td className={`${CELL} hidden whitespace-nowrap font-mono text-xs text-muted-foreground lg:table-cell`}>
                          {computeSizing(app.infra.compute_type) === 'machine' ? `${app.cpu} vCPU · ${app.memory} GB · ` : ''}:{app.port}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
