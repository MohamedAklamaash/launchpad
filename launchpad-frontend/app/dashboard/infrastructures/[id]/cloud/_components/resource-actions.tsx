'use client';

import { useMemo, useState } from 'react';
import { Plus, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Notice } from '@/components/ui/notice';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { confirmationMatches, consequenceText, diffTags, isReservedTagKey, tagDiffSummary, toActionError, validateTagEdit } from '@/lib/inventory-actions';
import type { ActionError } from '@/lib/inventory-actions';
import { NO_PERMISSION_HINT } from '@/lib/use-org-role';
import type { ActionSpec, InventoryActionResult, InventoryItem } from '@/types/inventory';

interface Props {
  item: InventoryItem;
  infraId: string;
  catalog: ActionSpec[];
  /** The server said the signed-in user may act (owner or admin). */
  canAct: boolean;
  /** Opens the Refresh policy dialog, the next step when the account refuses an action. */
  onRefreshPolicy?: () => void;
  /** Called with the server's answer so the page can show the new state now and reload the inventory. */
  onDone: (result: InventoryActionResult, item: InventoryItem) => void;
}

/**
 * The Actions section of the resource drawer: one button per action the API lists for this row.
 * Nothing here knows a provider or a resource type; the catalog and the per-row availability come
 * from the inventory response. A disabled action says why, and a missing grant says "Allow actions".
 */
export function ResourceActions({ item, infraId, catalog, canAct, onRefreshPolicy, onDone }: Props) {
  const [open, setOpen] = useState<ActionSpec | null>(null);
  const rows = (item.available_actions ?? [])
    .map((a) => ({
      availability: a,
      spec: catalog.find((s) => s.id === a.id && s.kinds.includes(item.kind)),
    }))
    .filter((r): r is { availability: typeof r.availability; spec: ActionSpec } => r.spec !== undefined);
  if (rows.length === 0) return null;
  const managed = item.launchpad_managed;

  return (
    <section aria-label="Actions" className="space-y-2">
      <h3 className="text-xs font-medium text-foreground">Actions</h3>
      <div className="flex flex-wrap gap-2">
        {rows.map(({ availability, spec }) => {
          const enabled = canAct && availability.enabled;
          return (
            <Button
              key={spec.id + spec.label}
              variant={spec.destructive ? 'destructive' : 'outline'}
              size="sm"
              disabled={!enabled}
              title={!canAct ? NO_PERMISSION_HINT : (availability.reason ?? undefined)}
              onClick={() => setOpen(spec)}
            >
              {spec.label}
            </Button>
          );
        })}
      </div>
      {!canAct ? (
        <p className="text-xs text-muted-foreground">Owners and admins can change resources. {NO_PERMISSION_HINT}</p>
      ) : managed ? (
        <p className="text-xs text-muted-foreground">
          Launchpad manages this resource, so it cannot be changed here. Change it from its application or infrastructure page.
        </p>
      ) : (
        rows.some((r) => !r.availability.enabled) && (
          <ul className="space-y-0.5 text-xs text-muted-foreground">
            {rows
              .filter((r) => !r.availability.enabled && r.availability.reason)
              .map((r) => (
                <li key={r.spec.label}>
                  {r.spec.label}: {r.availability.reason}
                </li>
              ))}
          </ul>
        )
      )}

      {open && (
        <ActionDialog
          key={open.id + open.label}
          spec={open}
          item={item}
          infraId={infraId}
          onClose={() => setOpen(null)}
          onRefreshPolicy={onRefreshPolicy}
          onDone={(result) => {
            setOpen(null);
            onDone(result, item);
          }}
        />
      )}
    </section>
  );
}

function ActionDialog({
  spec,
  item,
  infraId,
  onClose,
  onRefreshPolicy,
  onDone,
}: {
  spec: ActionSpec;
  item: InventoryItem;
  infraId: string;
  onClose: () => void;
  onRefreshPolicy?: () => void;
  onDone: (result: InventoryActionResult) => void;
}) {
  const isTags = spec.id === 'tags';
  const [typed, setTyped] = useState('');
  const [tags, setTags] = useState<Record<string, string>>(item.tags);
  const [newKey, setNewKey] = useState('');
  const [newValue, setNewValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ActionError | null>(null);

  const diff = useMemo(() => diffTags(item.tags, tags), [item.tags, tags]);
  const tagProblem = isTags ? validateTagEdit(diff) : null;
  const ready = isTags ? tagProblem === null : !spec.typed_confirmation || confirmationMatches(typed, item);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await infrastructureApi.runInventoryAction(infraId, {
        action: spec.id,
        kind: item.kind,
        resource_id: item.id,
        region: item.region,
        ...(spec.typed_confirmation ? { confirm_name: typed.trim() } : {}),
        ...(isTags ? { tags: diff.set, remove_tags: diff.remove } : {}),
      });
      if (result.outcome === 'already') toast.info(result.message);
      else toast.success(result.message);
      onDone(result);
    } catch (err) {
      setError(toActionError(err));
    } finally {
      setBusy(false);
    }
  };

  const addTag = () => {
    const key = newKey.trim();
    if (!key) return;
    setTags((prev) => ({ ...prev, [key]: newValue }));
    setNewKey('');
    setNewValue('');
  };

  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{spec.title}</DialogTitle>
          <DialogDescription>{consequenceText(spec, item.name)}</DialogDescription>
        </DialogHeader>

        {isTags && (
          <div className="space-y-3">
            <ul className="space-y-2" aria-label="Tags">
              {Object.entries(tags).map(([key, value]) => {
                const reserved = isReservedTagKey(key);
                return (
                  <li key={key} className="flex items-center gap-2">
                    <span className="w-2/5 truncate font-mono text-xs text-muted-foreground" title={key}>
                      {key}
                    </span>
                    <Input
                      aria-label={`Value of ${key}`}
                      value={value}
                      disabled={reserved}
                      onChange={(e) => setTags((prev) => ({ ...prev, [key]: e.target.value }))}
                      className="h-8 flex-1 font-mono text-xs"
                    />
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Remove tag ${key}`}
                      disabled={reserved}
                      title={reserved ? 'Reserved: Launchpad and the cloud use this tag' : undefined}
                      onClick={() => setTags((prev) => Object.fromEntries(Object.entries(prev).filter(([k]) => k !== key)))}
                    >
                      <X className="size-3.5" aria-hidden="true" />
                    </Button>
                  </li>
                );
              })}
              {Object.keys(tags).length === 0 && <li className="text-xs text-muted-foreground">No tags yet.</li>}
            </ul>
            <div className="flex items-end gap-2">
              <div className="flex-1 space-y-1">
                <Label htmlFor="new-tag-key" className="text-xs text-muted-foreground">
                  New tag key
                </Label>
                <Input id="new-tag-key" value={newKey} onChange={(e) => setNewKey(e.target.value)} className="h-8 font-mono text-xs" autoComplete="off" />
              </div>
              <div className="flex-1 space-y-1">
                <Label htmlFor="new-tag-value" className="text-xs text-muted-foreground">
                  Value
                </Label>
                <Input
                  id="new-tag-value"
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && addTag()}
                  className="h-8 font-mono text-xs"
                  autoComplete="off"
                />
              </div>
              <Button variant="outline" size="sm" onClick={addTag} disabled={!newKey.trim()}>
                <Plus className="size-3.5" aria-hidden="true" />
                Add tag
              </Button>
            </div>
            <p className="text-xs text-muted-foreground" aria-live="polite">
              {tagProblem && Object.keys(diff.set).length + diff.remove.length > 0 ? tagProblem : tagDiffSummary(diff) || 'No changes yet.'}
            </p>
          </div>
        )}

        {spec.typed_confirmation && (
          <div className="space-y-1.5">
            <Label htmlFor="action-confirm" className="text-xs text-muted-foreground">
              Type <span className="font-mono text-foreground">{item.name}</span> to confirm
            </Label>
            <Input id="action-confirm" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" placeholder={item.name} />
          </div>
        )}

        {error && (
          <Notice
            tone={error.code === 'grant_missing' ? 'warning' : 'destructive'}
            title={error.code === 'grant_missing' ? 'Allow actions: refresh policy' : 'Not done'}
            action={
              error.code === 'grant_missing' && onRefreshPolicy ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    onClose();
                    onRefreshPolicy();
                  }}
                >
                  Refresh policy
                </Button>
              ) : undefined
            }
          >
            {error.message}
            {error.needs.length > 0 && <span className="mt-1 block font-mono text-2xs">{error.needs.join(', ')}</span>}
          </Notice>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant={spec.destructive ? 'destructive' : 'default'} onClick={() => void submit()} disabled={!ready || busy}>
            {busy ? 'Working…' : isTags ? 'Save tags' : spec.label}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
