'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { ArrowRight, Boxes } from 'lucide-react';
import { Skeleton } from '@/components/ui/skeleton';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { adapterFor } from '@/lib/providers';
import { providerOf } from '@/lib/cloud-providers';
import type { Infrastructure } from '@/types/infrastructure';
import type { Inventory } from '@/types/inventory';
import { inventorySentence } from '@/lib/inventory';

/**
 * One line on the infrastructure page: what already exists in the connected account, from the
 * cached inventory, with the way to the full page. Hidden when the provider cannot list anything.
 */
export function YourCloudCard({ infra }: { infra: Infrastructure }) {
  const [inventory, setInventory] = useState<Inventory | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'unread' | 'hidden' | 'failed'>(infra.is_cloud_authenticated ? 'loading' : 'hidden');

  useEffect(() => {
    if (!infra.is_cloud_authenticated) return;
    let live = true;
    infrastructureApi
      // Cached only: the card never reads the account itself; the full page does, on purpose.
      .getInventory(infra.id, { pageSize: 1, cachedOnly: true })
      .then((data) => {
        if (!live) return;
        if (data === null) {
          setState('unread');
          return;
        }
        setInventory(data);
        setState('ready');
      })
      .catch((err: unknown) => {
        if (!live) return;
        const code = (err as { response?: { data?: { code?: string } } })?.response?.data?.code;
        setState(code === 'discovery_unavailable' || code === 'infrastructure_not_connected' ? 'hidden' : 'failed');
      });
    return () => {
      live = false;
    };
  }, [infra.id, infra.is_cloud_authenticated]);

  if (state === 'hidden') return null;
  const adapter = adapterFor(providerOf(infra));
  const href = `/dashboard/infrastructures/${infra.id}/cloud`;

  return (
    <Link
      href={href}
      aria-label="Your cloud"
      className="group flex items-center gap-3 rounded-lg border border-border bg-card px-4 py-3 outline-none transition-colors hover:border-hairline-strong focus-visible:ring-2 focus-visible:ring-ring/60"
    >
      <span className="flex size-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface-1 text-muted-foreground">
        <Boxes className="size-4" aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-foreground">Your cloud</span>
        {state === 'loading' ? (
          <Skeleton className="mt-1 h-3 w-64 max-w-full" />
        ) : state === 'unread' ? (
          <span className="block text-xs text-muted-foreground">Not read yet. Open to list the networks, clusters, databases, storage and more already in your {adapter.accountNoun}.</span>
        ) : state === 'failed' ? (
          <span className="block text-xs text-muted-foreground">Could not read your {adapter.accountNoun} just now. Open to try again.</span>
        ) : inventory ? (
          <span className="block truncate text-xs text-muted-foreground">
            {inventorySentence(inventory.summary, inventory.regions_scanned).replace(/\.$/, '')} already in your {adapter.accountNoun}
            {inventory.findings_summary.total > 0
              ? `; ${inventory.findings_summary.total} findings${inventory.findings_summary.by_severity.high > 0 ? `, ${inventory.findings_summary.by_severity.high} high` : ''}`
              : ''}
            {inventory.partial ? '. Some services could not be read.' : '.'}
            {inventory.simulated ? ' Simulated.' : ''}
          </span>
        ) : null}
      </span>
      <ArrowRight className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
    </Link>
  );
}
