'use client';

import { useEffect, useState } from 'react';
import { Network } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Skeleton } from '@/components/ui/skeleton';
import { TONE_DOT } from '@/components/ui/status-badge';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { inventoryStatusTone, isNetworkKind, kindLabel, SEVERITY_TONE, worstSeverity } from '@/lib/inventory';
import { cn } from '@/lib/utils';
import type { Inventory, InventoryItem, InventoryTopology } from '@/types/inventory';

function Chip({ item, onSelect }: { item: InventoryItem; onSelect: (item: InventoryItem) => void }) {
  const status = inventoryStatusTone(item.status);
  const worst = worstSeverity(item.flags);
  return (
    <button
      type="button"
      onClick={() => onSelect(item)}
      className="flex w-full items-center gap-2 rounded-md border border-border bg-card px-2.5 py-1.5 text-left text-xs outline-none transition-colors hover:border-hairline-strong focus-visible:ring-2 focus-visible:ring-ring/60"
      aria-label={`${item.name}, ${kindLabel(item.kind)}`}
    >
      <span className={cn('size-1.5 shrink-0 rounded-full', TONE_DOT[status.tone])} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium text-foreground">{item.name}</span>
        <span className="block truncate font-mono text-2xs text-muted-foreground">{kindLabel(item.kind)}</span>
      </span>
      {worst && <span className={cn('size-1.5 shrink-0 rounded-full ring-2 ring-background', TONE_DOT[SEVERITY_TONE[worst]])} aria-label={`${worst} severity signal`} />}
      {item.launchpad_managed && <span className="rounded-sm border border-brand/30 bg-brand-soft px-1 font-mono text-[0.625rem] leading-4 text-brand">LP</span>}
    </button>
  );
}

/**
 * One network and what sits in it: subnets as columns (public ones marked), the rows placed in each
 * subnet, and the network-wide rows (gateways, route tables, security groups) underneath. Built only
 * from the rows' relations, so it works for any provider that links its rows.
 */
export function TopologyView({
  infraId,
  inventory,
  networkId,
  onPickNetwork,
  onSelect,
}: {
  infraId: string;
  inventory: Inventory;
  networkId: string | null;
  onPickNetwork: (id: string) => void;
  onSelect: (item: InventoryItem) => void;
}) {
  const [networks, setNetworks] = useState<InventoryItem[] | null>(null);
  const [topology, setTopology] = useState<InventoryTopology | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading');

  useEffect(() => {
    let live = true;
    infrastructureApi
      .getInventory(infraId, { category: 'networks', pageSize: 200, regions: inventory.regions_scanned.filter((r) => !inventory.default_regions.includes(r)) })
      .then((data) => {
        if (!live || !data) return;
        const nets = data.items.filter((i) => isNetworkKind(i.kind));
        setNetworks(nets);
        if (!networkId && nets[0]) onPickNetwork(nets[0].id);
      })
      .catch(() => live && setNetworks([]));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [infraId, inventory.fetched_at]);

  useEffect(() => {
    if (!networkId) return;
    let live = true;
    setState('loading');
    infrastructureApi
      .getInventoryTopology(infraId, networkId, inventory.regions_scanned.filter((r) => !inventory.default_regions.includes(r)))
      .then((data) => {
        if (!live) return;
        setTopology(data);
        setState('ready');
      })
      .catch(() => live && setState('failed'));
    return () => {
      live = false;
    };
  }, [infraId, networkId, inventory.fetched_at, inventory.regions_scanned, inventory.default_regions]);

  if (networks && networks.length === 0) {
    return <EmptyState icon={Network} title="No networks to draw" description={`Launchpad found no network in ${inventory.regions_scanned.join(', ') || 'this account'}, or the networks section could not be read.`} />;
  }

  return (
    <div className="space-y-4" role="region" aria-label="Network topology">
      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor="topology-network" className="text-xs text-muted-foreground">
          Network
        </label>
        <Select value={networkId ?? undefined} onValueChange={(id) => id && onPickNetwork(id)}>
          <SelectTrigger id="topology-network" aria-label="Network" className="h-8 w-80 max-w-full text-xs">
            <SelectValue placeholder="Pick a network" />
          </SelectTrigger>
          <SelectContent>
            {(networks ?? []).map((n) => (
              <SelectItem key={n.id} value={n.id} className="text-xs">
                <span className="font-medium">{n.name}</span>
                <span className="ml-2 font-mono text-muted-foreground">
                  {n.attributes.cidr ?? ''} {n.region ?? ''}
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {state === 'loading' || !topology ? (
        <div className="space-y-3" role="status" aria-busy="true" aria-label="Drawing the network">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-48 w-full" />
        </div>
      ) : state === 'failed' ? (
        <EmptyState icon={Network} title="Could not draw this network" description="The inventory did not answer. Refresh and try again." />
      ) : (
        <div className="rounded-lg border border-border bg-card">
          <button
            type="button"
            onClick={() => onSelect(topology.network)}
            className="flex w-full flex-wrap items-center gap-3 border-b border-border px-4 py-3 text-left outline-none hover:bg-surface-1 focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            <Network className="size-4 text-muted-foreground" aria-hidden="true" />
            <span className="font-medium text-foreground">{topology.network.name}</span>
            <span className="font-mono text-xs text-muted-foreground">
              {topology.network.attributes.cidr ?? topology.network.id} · {topology.network.region ?? ''}
            </span>
            <span className="ml-auto font-mono text-xs text-muted-foreground">
              {topology.subnets.length} subnets · {topology.subnets.reduce((n, s) => n + s.items.length, 0) + topology.unplaced.length} resources
            </span>
          </button>

          <div className="grid gap-3 p-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4" data-testid="topology-subnets">
            {topology.subnets.length === 0 && <p className="text-xs text-muted-foreground">No subnet in this network.</p>}
            {topology.subnets.map(({ subnet, items }) => {
              const isPublic = subnet.attributes.exposure === 'public' || subnet.flags.includes('public_subnet');
              return (
                <div key={subnet.id} className="flex min-w-0 flex-col gap-2 rounded-md border border-border bg-card p-3">
                  <button type="button" onClick={() => onSelect(subnet)} className="flex items-baseline gap-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
                    <span className="truncate text-xs font-medium text-foreground">{subnet.name}</span>
                    <span className={cn('rounded-sm border px-1 font-mono text-[0.625rem] leading-4', isPublic ? 'border-warning/40 text-warning' : 'border-border text-muted-foreground')}>
                      {isPublic ? 'public' : 'private'}
                    </span>
                  </button>
                  <p className="font-mono text-2xs text-muted-foreground">
                    {subnet.attributes.cidr ?? ''} {subnet.attributes.zone ?? ''}
                    {subnet.counts.free_ips !== undefined ? ` · ${subnet.counts.free_ips} free IPs` : ''}
                  </p>
                  {items.length === 0 ? (
                    <p className="text-2xs text-faint">Empty</p>
                  ) : (
                    <div className="space-y-1">
                      {items.map((item) => (
                        <Chip key={item.id} item={item} onSelect={onSelect} />
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {topology.unplaced.length > 0 && (
            <div className="border-t border-border p-3">
              <p className="mb-2 text-xs text-muted-foreground">Network-wide: gateways, route tables, security groups and anything not placed in a subnet</p>
              <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {topology.unplaced.map((item) => (
                  <Chip key={item.id} item={item} onSelect={onSelect} />
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
