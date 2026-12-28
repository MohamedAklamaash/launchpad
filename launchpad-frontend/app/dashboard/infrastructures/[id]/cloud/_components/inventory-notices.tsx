'use client';

import { Boxes, ShieldAlert } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import type { Inventory, InventorySection } from '@/types/inventory';

export function SimulatedNotice({ accountNoun }: { accountNoun: string }) {
  return (
    <Notice tone="info" title="Simulated inventory">
      Demo mode shows a realistic example of what this page lists. Nothing was read from a cloud account; your {accountNoun} is
      untouched.
    </Notice>
  );
}

/** Which read actions the connected role refused, and the one way to fix it. */
export function NoAccessNotice({
  section,
  principal,
  policyNoun,
  canRefreshPolicy,
  onRefreshPolicy,
}: {
  section: InventorySection;
  principal: string;
  policyNoun: string;
  canRefreshPolicy: boolean;
  onRefreshPolicy: () => void;
}) {
  const denied = section.access.filter((a) => a.status === 'denied');
  const regions = [...new Set(denied.map((a) => a.region).filter((r): r is string => !!r))];
  const actions = [...new Set(denied.flatMap((a) => (a.actions.length ? a.actions : section.actions)))];
  return (
    <Notice
      tone="warning"
      title={`No access to ${section.label.toLowerCase()}`}
      action={
        canRefreshPolicy ? (
          <Button size="sm" variant="outline" onClick={onRefreshPolicy}>
            Refresh {policyNoun}
          </Button>
        ) : undefined
      }
    >
      <p>
        {principal} is not allowed to list them{regions.length ? ` in ${regions.join(', ')}` : ''}. Launchpad needs these read-only
        actions:
      </p>
      <p className="mt-1 font-mono text-xs break-all">{actions.join(', ')}</p>
      {!canRefreshPolicy && <p className="mt-1">An owner or admin can grant them from the Refresh {policyNoun} command.</p>}
    </Notice>
  );
}

export function UnsupportedNotice({ section, providerLabel }: { section: InventorySection; providerLabel: string }) {
  return (
    <Notice tone="info" title={`${section.label} are not listed for ${providerLabel} yet`}>
      {section.access[0]?.message ?? `Launchpad does not list ${section.label.toLowerCase()} on ${providerLabel} yet.`} The other sections are
      unaffected.
    </Notice>
  );
}

export function ReadFailureNotice({ section, onRetry }: { section: InventorySection; onRetry: () => void }) {
  const failed = section.access.filter((a) => a.status === 'error' || a.status === 'timeout');
  if (failed.length === 0) return null;
  return (
    <Notice
      tone="warning"
      title={failed.every((a) => a.status === 'timeout') ? `Reading ${section.label.toLowerCase()} took too long` : `Could not read ${section.label.toLowerCase()}`}
      action={
        <Button size="sm" variant="outline" onClick={onRetry}>
          Try again
        </Button>
      }
    >
      {failed.map((a) => a.message).filter(Boolean).join(' ') || 'The cloud did not answer in time.'}
    </Notice>
  );
}

export function WhatLaunchpadReads({ inventory, principal }: { inventory: Inventory; principal: string }) {
  return (
    <details className="rounded-lg border border-border bg-card px-4 py-3 text-sm">
      <summary className="flex cursor-pointer items-center gap-2 font-medium text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
        <ShieldAlert className="size-3.5 text-muted-foreground" aria-hidden="true" />
        What Launchpad reads to build this page
      </summary>
      <p className="mt-2 text-muted-foreground">
        Only list and describe calls, made as {principal}. No secret, kubeconfig, connection string or environment variable is read, and
        nothing is changed.
      </p>
      <p className="mt-2 font-mono text-xs text-muted-foreground break-all">{inventory.read_actions.join(', ')}</p>
    </details>
  );
}

export function EmptySection({
  section,
  regions,
  filtered,
  onClearFilters,
}: {
  section: InventorySection;
  regions: string[];
  filtered: boolean;
  onClearFilters: () => void;
}) {
  if (filtered) {
    return (
      <EmptyState
        icon={Boxes}
        title={`No ${section.label.toLowerCase()} match`}
        description="Nothing in this section matches the search or filters."
        action={
          <Button variant="outline" onClick={onClearFilters}>
            Clear filters
          </Button>
        }
      />
    );
  }
  return (
    <EmptyState
      icon={Boxes}
      title={`No ${section.label.toLowerCase()} here`}
      description={
        regions.length
          ? `Launchpad looked in ${regions.join(', ')} and found none. Add a region above to look elsewhere.`
          : 'Launchpad found none in this account.'
      }
    />
  );
}
