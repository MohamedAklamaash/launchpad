'use client';

import Link from 'next/link';
import { ExternalLink, Network, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { RelativeTime } from '@/components/ui/relative-time';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { TONE_DOT } from '@/components/ui/status-badge';
import { attributeLabel, countLabel, detailLabel, flagLabel, formatDailyShort, formatMonthlyShort, isNetworkKind, kindLabel, RELATION_LABELS, SEVERITY_LABEL, SEVERITY_TONE } from '@/lib/inventory';
import { cn } from '@/lib/utils';
import type { ActionSpec, InventoryActionResult, InventoryItem } from '@/types/inventory';
import { ItemStatus, ManagedChip } from './inventory-table';
import { ResourceActions } from './resource-actions';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] gap-3 border-b border-border py-2 text-xs last:border-0">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words font-mono text-foreground">{children}</dd>
    </div>
  );
}

function DetailTable({ title, rows }: { title: string; rows: Record<string, string | number | boolean | null>[] }) {
  if (rows.length === 0) return null;
  const columns = Array.from(new Set(rows.flatMap((r) => Object.keys(r))));
  return (
    <section aria-label={title} className="space-y-1.5">
      <h3 className="text-xs font-medium text-foreground">
        {title} <span className="font-mono text-2xs text-faint">{rows.length}</span>
      </h3>
      <div className="overflow-x-auto rounded-md border border-border">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-border bg-surface-1 text-left text-muted-foreground">
              {columns.map((c) => (
                <th key={c} scope="col" className="px-2 py-1.5 font-medium">
                  {attributeLabel(c)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className="border-b border-border last:border-0">
                {columns.map((c) => (
                  <td key={c} className="px-2 py-1.5 font-mono text-foreground">
                    {row[c] === null || row[c] === undefined ? '—' : String(row[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/**
 * Everything Launchpad read about one row: status, attributes, counts, tags, the rows it points
 * at, its structured details (rules, routes, listeners) and its signals, with the one-click ways
 * out: the console, the network's topology, the related rows in the table, and for a Launchpad-
 * managed row the teardown flow.
 */
export function ResourceDrawer({
  item,
  infraId,
  consoleLabel,
  canTeardown,
  actionCatalog,
  canAct,
  onRefreshPolicy,
  onActionDone,
  onOpenChange,
  onShowRelated,
  onShowTopology,
}: {
  item: InventoryItem | null;
  infraId: string;
  consoleLabel: string;
  /** Owners and admins only: the teardown flow deletes the whole infrastructure. */
  canTeardown: boolean;
  /** What the provider lets a user do to a row, from the inventory response; nothing here names a provider. */
  actionCatalog: ActionSpec[];
  canAct: boolean;
  onRefreshPolicy?: () => void;
  onActionDone: (result: InventoryActionResult, item: InventoryItem) => void;
  onOpenChange: (open: boolean) => void;
  onShowRelated: (id: string) => void;
  onShowTopology: (networkId: string) => void;
}) {
  return (
    <Sheet open={item !== null} onOpenChange={onOpenChange}>
      <SheetContent className="overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:w-[520px] data-[side=right]:sm:max-w-[680px]" aria-label={item ? `${item.name} details` : 'Resource details'}>
        {item && (
          <>
            <SheetHeader className="px-4 pb-0 pr-12 pt-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-2xs uppercase tracking-wide text-muted-foreground">{kindLabel(item.kind)}</span>
                <ManagedChip managed={item.launchpad_managed} />
              </div>
              <SheetTitle className="break-words">{item.name}</SheetTitle>
              <SheetDescription className="break-all font-mono text-xs">{item.id}</SheetDescription>
            </SheetHeader>

            <div className="min-w-0 space-y-5 px-4 pb-6">
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <ItemStatus item={item} />
                {item.region && <span className="font-mono text-muted-foreground">{item.region}</span>}
                {item.created_at && (
                  <span className="text-muted-foreground">
                    created <RelativeTime value={item.created_at} />
                  </span>
                )}
              </div>

              <div className="flex flex-wrap gap-2">
                {item.console_url && (
                  <a href={item.console_url} target="_blank" rel="noopener noreferrer" className={buttonVariants({ variant: 'outline', size: 'sm' })}>
                    <ExternalLink className="size-3.5" aria-hidden="true" />
                    Open in the {consoleLabel}
                  </a>
                )}
                {isNetworkKind(item.kind) && (
                  <Button variant="outline" size="sm" onClick={() => onShowTopology(item.id)}>
                    <Network className="size-3.5" aria-hidden="true" />
                    View topology
                  </Button>
                )}
                {(isNetworkKind(item.kind) || item.kind.endsWith(':subnet')) && (
                  <Button variant="ghost" size="sm" onClick={() => onShowRelated(item.id)}>
                    Show what is in it
                  </Button>
                )}
                {item.launchpad_managed && canTeardown && (
                  <Link href={`/dashboard/infrastructures/${item.launchpad_infra_id ?? infraId}?action=delete-everything`} className={buttonVariants({ variant: 'ghost', size: 'sm' })}>
                    <Trash2 className="size-3.5" aria-hidden="true" />
                    Remove with the infrastructure
                  </Link>
                )}
              </div>

              <ResourceActions item={item} infraId={infraId} catalog={actionCatalog} canAct={canAct} onRefreshPolicy={onRefreshPolicy} onDone={onActionDone} />

              {item.flags.length > 0 && (
                <section aria-label="Signals" className="space-y-1.5">
                  <h3 className="text-xs font-medium text-foreground">Signals</h3>
                  <ul className="space-y-1">
                    {item.flags.map((flag) => {
                      const f = flagLabel(flag);
                      return (
                        <li key={flag} className="flex items-center gap-2 text-xs">
                          <span className={cn('size-1.5 rounded-full', TONE_DOT[SEVERITY_TONE[f.severity]])} aria-hidden="true" />
                          <span className="text-foreground">{f.label}</span>
                          <span className="font-mono text-2xs text-muted-foreground">{SEVERITY_LABEL[f.severity]}</span>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              )}

              <section aria-label="Attributes">
                <dl>
                  {item.version && <Row label="Version">{item.version}</Row>}
                  {Object.entries(item.attributes).map(([key, value]) => (
                    <Row key={key} label={attributeLabel(key)}>
                      {value}
                    </Row>
                  ))}
                  {Object.entries(item.counts).map(([key, value]) => (
                    <Row key={key} label={attributeLabel(key)}>
                      {countLabel(key, value)}
                    </Row>
                  ))}
                  <Row label="Est. cost">
                    {item.est_monthly_usd === null ? (
                      <span className="text-muted-foreground">varies{item.cost_note ? `: ${item.cost_note}` : ''}</span>
                    ) : (
                      <>
                        {formatMonthlyShort(item.est_monthly_usd)} ({formatDailyShort(item.est_monthly_usd)})
                        {item.cost_note && <span className="block font-sans text-muted-foreground">{item.cost_note}</span>}
                      </>
                    )}
                  </Row>
                </dl>
              </section>

              {Object.keys(item.relations).length > 0 && (
                <section aria-label="Related" className="space-y-1.5">
                  <h3 className="text-xs font-medium text-foreground">Related</h3>
                  <dl>
                    {Object.entries(item.relations).map(([key, ids]) => (
                      <Row key={key} label={RELATION_LABELS[key] ?? key}>
                        <span className="flex flex-wrap gap-1">
                          {(ids ?? []).map((id) => (
                            <button
                              key={id}
                              type="button"
                              onClick={() => onShowRelated(id)}
                              className="rounded-sm border border-border px-1.5 py-px break-all text-left font-mono text-xs text-brand outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring/60"
                              title="Show the rows in it"
                            >
                              {id}
                            </button>
                          ))}
                        </span>
                      </Row>
                    ))}
                  </dl>
                </section>
              )}

              {Object.entries(item.details).map(([key, rows]) => (
                <DetailTable key={key} title={detailLabel(key)} rows={rows} />
              ))}

              <section aria-label="Tags" className="space-y-1.5">
                <h3 className="text-xs font-medium text-foreground">
                  Tags <span className="font-mono text-2xs text-faint">{Object.keys(item.tags).length}</span>
                </h3>
                {Object.keys(item.tags).length === 0 ? (
                  <p className="break-words text-xs text-muted-foreground">No tags. Owner and purpose cannot be traced from the cloud itself.</p>
                ) : (
                  <dl>
                    {Object.entries(item.tags).map(([key, value]) => (
                      <Row key={key} label={key}>
                        {value || <span className="text-faint">empty</span>}
                      </Row>
                    ))}
                  </dl>
                )}
              </section>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
