'use client';

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useTheme } from 'next-themes';
import { BookOpen, Boxes, Database, LayoutGrid, Moon, Plus, Rocket, Search, Server, Settings, ShieldAlert, Sun, Users } from 'lucide-react';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { ProviderMark } from '@/components/provider-mark';
import { StatusBadge } from '@/components/ui/status-badge';
import { adapterFor, computeLabel, providerOf, regionOf } from '@/lib/cloud-providers';
import { routeHelp } from '@/lib/docs-nav';
import { useCatalogStore } from '@/lib/store/catalog';
import { useOrgRole } from '@/lib/use-org-role';
import { cn } from '@/lib/utils';

type Item = {
  id: string;
  group: 'Go to' | 'Infrastructure' | 'Your cloud' | 'Applications' | 'Databases' | 'Actions';
  title: string;
  detail?: string;
  keywords: string;
  icon?: React.ReactNode;
  status?: string;
  run: () => void;
};

const MAX_PER_GROUP = 6;

export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const router = useRouter();
  const pathname = usePathname();
  const { setTheme, resolvedTheme } = useTheme();
  const { org } = useOrgRole();
  const catalog = useCatalogStore();
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const listId = useId();
  const listRef = useRef<HTMLUListElement>(null);

  const load = useCatalogStore((s) => s.load);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const go = useCallback(
    (href: string) => {
      onOpenChange(false);
      router.push(href);
    },
    [onOpenChange, router],
  );

  const items = useMemo<Item[]>(() => {
    const help = routeHelp(pathname);
    const pages: Item[] = [
      { id: 'overview', group: 'Go to', title: 'Overview', keywords: 'home dashboard', icon: <LayoutGrid className="size-4" />, run: () => go('/dashboard') },
      { id: 'infras', group: 'Go to', title: 'Infrastructure', keywords: 'cloud accounts', icon: <Server className="size-4" />, run: () => go('/dashboard/infrastructures') },
      { id: 'apps', group: 'Go to', title: 'Applications', keywords: 'apps deploys', icon: <Rocket className="size-4" />, run: () => go('/dashboard/applications') },
      ...(org ? [{ id: 'members', group: 'Go to' as const, title: 'Members', keywords: 'team invite roles', icon: <Users className="size-4" />, run: () => go(`/dashboard/organizations/${org.id}/members`) }] : []),
      { id: 'settings', group: 'Go to', title: 'Settings', keywords: 'account organization', icon: <Settings className="size-4" />, run: () => go('/dashboard/settings') },
      { id: 'help', group: 'Go to', title: `Docs: ${help.title}`, detail: 'Help for this screen', keywords: 'docs help guide', icon: <BookOpen className="size-4" />, run: () => go(help.href) },
    ];
    const actions: Item[] = [
      { id: 'new-infra', group: 'Actions', title: 'Connect a cloud account', detail: 'New infrastructure', keywords: 'add create new infrastructure aws gcp azure kubernetes', icon: <Plus className="size-4" />, run: () => go('/dashboard/infrastructures/new') },
      { id: 'new-app', group: 'Actions', title: 'Deploy an application', detail: 'From a GitHub repository', keywords: 'new app deploy repo', icon: <Rocket className="size-4" />, run: () => go('/dashboard/applications/new') },
      {
        id: 'theme',
        group: 'Actions',
        title: resolvedTheme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme',
        keywords: 'theme dark light appearance',
        icon: resolvedTheme === 'dark' ? <Sun className="size-4" /> : <Moon className="size-4" />,
        run: () => {
          setTheme(resolvedTheme === 'dark' ? 'light' : 'dark');
          onOpenChange(false);
        },
      },
    ];
    const infraName = new Map(catalog.infrastructures.map((i) => [i.id, i.name]));
    const infras: Item[] = catalog.infrastructures.map((i) => {
      const provider = providerOf(i);
      return {
        id: `infra-${i.id}`,
        group: 'Infrastructure',
        title: i.name,
        detail: [adapterFor(provider).label, computeLabel(i.compute_type), regionOf(i)].filter(Boolean).join(' / '),
        keywords: `${i.code} ${provider} ${i.compute_type} ${regionOf(i) ?? ''} ${i.status}`,
        icon: <ProviderMark provider={provider} size={16} />,
        status: i.status,
        run: () => go(`/dashboard/infrastructures/${i.id}`),
      };
    });
    const clouds: Item[] = catalog.infrastructures
      .filter((i) => i.is_cloud_authenticated)
      .flatMap((i) => {
        const provider = providerOf(i);
        return [
          {
            id: `cloud-${i.id}`,
            group: 'Your cloud' as const,
            title: `Your cloud: ${i.name}`,
            detail: `What already exists in the ${adapterFor(provider).accountNoun}`,
            keywords: `inventory discovery vpc network existing resources ${i.code} ${provider}`,
            icon: <Boxes className="size-4 text-muted-foreground" />,
            run: () => go(`/dashboard/infrastructures/${i.id}/cloud`),
          },
          {
            id: `findings-${i.id}`,
            group: 'Your cloud' as const,
            title: `Findings: ${i.name}`,
            detail: 'Public exposure, cost leaks, untagged resources',
            keywords: `findings security exposure cost leak untagged idle ${i.code} ${provider}`,
            icon: <ShieldAlert className="size-4 text-muted-foreground" />,
            run: () => go(`/dashboard/infrastructures/${i.id}/cloud?view=findings`),
          },
        ];
      });
    const apps: Item[] = catalog.applications.map((a) => ({
      id: `app-${a.id}`,
      group: 'Applications',
      title: a.name,
      detail: [infraName.get(a.infrastructure_id), a.branch].filter(Boolean).join(' · '),
      keywords: `${a.branch} ${a.status} ${infraName.get(a.infrastructure_id) ?? ''}`,
      icon: <Rocket className="size-4 text-muted-foreground" />,
      status: a.status,
      run: () => go(`/dashboard/applications/${a.id}`),
    }));
    const dbs: Item[] = catalog.databases.map((d) => ({
      id: `db-${d.id}`,
      group: 'Databases',
      title: d.name,
      detail: [d.engine, d.engine_version, infraName.get(d.infrastructure_id)].filter(Boolean).join(' · '),
      keywords: `${d.engine} ${d.status} ${infraName.get(d.infrastructure_id) ?? ''}`,
      icon: <Database className="size-4 text-muted-foreground" />,
      status: d.status,
      run: () => go(`/dashboard/infrastructures/${d.infrastructure_id}#databases`),
    }));
    return [...pages, ...infras, ...clouds, ...apps, ...dbs, ...actions];
  }, [catalog.applications, catalog.databases, catalog.infrastructures, go, onOpenChange, org, pathname, resolvedTheme, setTheme]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const counts = new Map<string, number>();
    return items.filter((it) => {
      if (q && !`${it.title} ${it.detail ?? ''} ${it.keywords}`.toLowerCase().includes(q)) return false;
      const n = counts.get(it.group) ?? 0;
      if (!q && n >= MAX_PER_GROUP) return false;
      counts.set(it.group, n + 1);
      return true;
    });
  }, [items, query]);

  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, visible.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === 'Enter' && visible[active]) {
      e.preventDefault();
      visible[active].run();
    }
  };

  let lastGroup: string | null = null;
  const activeId = visible[active] ? `${listId}-${visible[active].id}` : undefined;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} className="top-[12vh] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogTitle className="sr-only">Search and jump to</DialogTitle>
        <div className="flex items-center gap-2.5 border-b border-border px-3.5">
          <Search className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-activedescendant={activeId}
            aria-autocomplete="list"
            aria-label="Search infrastructures, applications, databases and pages"
            placeholder="Jump to an infrastructure, app, database or page"
            className="h-12 w-full bg-transparent text-base outline-none placeholder:text-muted-foreground sm:text-sm"
          />
          <kbd className="hidden rounded-sm border border-border px-1.5 font-mono text-2xs text-muted-foreground sm:block">Esc</kbd>
        </div>
        <ul ref={listRef} id={listId} role="listbox" aria-label="Results" className="max-h-[min(60vh,26rem)] overflow-y-auto py-1.5">
          {visible.length === 0 && (
            <li className="px-4 py-8 text-center text-sm text-muted-foreground" role="presentation">
              {catalog.status === 'loading' ? 'Loading…' : `Nothing matches “${query}”.`}
            </li>
          )}
          {visible.map((it, idx) => {
            const heading = it.group !== lastGroup ? it.group : null;
            lastGroup = it.group;
            const selected = idx === active;
            return (
              <li key={it.id} role="presentation">
                {heading && <p className="px-3.5 pb-1 pt-2.5 font-mono text-2xs text-muted-foreground">{heading}</p>}
                <div
                  id={`${listId}-${it.id}`}
                  role="option"
                  aria-selected={selected}
                  data-index={idx}
                  onMouseMove={() => setActive(idx)}
                  onClick={it.run}
                  className={cn('mx-1.5 flex cursor-pointer items-center gap-3 rounded-md px-2 py-2 text-sm', selected ? 'bg-surface-3 text-foreground' : 'text-foreground/90')}
                >
                  <span className="flex size-5 shrink-0 items-center justify-center text-muted-foreground">{it.icon}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{it.title}</span>
                    {it.detail && <span className="block truncate text-xs text-muted-foreground">{it.detail}</span>}
                  </span>
                  {it.status && <StatusBadge status={it.status} className="shrink-0" />}
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex items-center gap-3 border-t border-border px-3.5 py-2 font-mono text-2xs text-muted-foreground">
          <span><kbd>↑↓</kbd> move</span>
          <span><kbd>↵</kbd> open</span>
          <span className="ml-auto">{catalog.status === 'error' ? 'Could not load your resources' : `${catalog.infrastructures.length} infrastructures · ${catalog.applications.length} apps`}</span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
