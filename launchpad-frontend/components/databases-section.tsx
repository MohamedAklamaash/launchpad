'use client';

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Database as DatabaseIcon, Plus, Trash2 } from 'lucide-react';
import { StatusBadge } from '@/components/ui/status-badge';
import { EmptyState } from '@/components/ui/empty-state';
import { StatusRail } from '@/components/ui/data-table';
import { Skeleton } from '@/components/ui/skeleton';
import { toast } from 'sonner';
import { databaseApi } from '@/lib/api/databases';
import { DatabaseCreate, DatabaseEngine, ManagedDatabase } from '@/types/database';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { BrandMarkIcon } from '@/components/brand-mark';
import { adapterFor, type DatabaseEngineSpec } from '@/lib/providers';
import { useProviders } from '@/lib/use-providers';
import { computeLabel, computeSupportsDatabases } from '@/lib/cloud-providers';

const IN_FLIGHT: string[] = ['PENDING', 'PROVISIONING', 'DELETING'];

const IN_FLIGHT_HINT: Record<string, string> = {
  PENDING: 'Creating the database. This usually takes 5 to 10 minutes.',
  PROVISIONING: 'Creating the database. This usually takes 5 to 10 minutes.',
  DELETING: 'Deleting. A final snapshot is taken first, which usually takes 5 to 10 minutes.',
};

const SIMULATED_HINT: Record<string, string> = {
  PENDING: 'Simulated: ready in a few seconds.',
  PROVISIONING: 'Simulated: ready in a few seconds.',
  DELETING: 'Simulated: deleted in a few seconds.',
};

interface Props {
  infraId: string;
  cloudProvider: string;
  computeType: string;
  simulated?: boolean;
  environmentActive: boolean;
  canManage: boolean;
}

function blankForm(engine: string, spec: DatabaseEngineSpec | undefined): DatabaseCreate {
  return {
    name: '',
    engine,
    engine_version: spec?.versions[0] ?? '',
    instance_class: spec?.instanceClasses[0] ?? '',
    allocated_storage: spec?.storage ? 20 : undefined,
  };
}

export function DatabasesSection({ infraId, cloudProvider, computeType, simulated = false, environmentActive, canManage }: Props) {
  const adapter = adapterFor(cloudProvider);
  const { providers } = useProviders();
  const offered = providers.find((p) => p.id === adapter.id)?.databases ?? [];
  const engineOptions = offered.length > 0 ? offered : Object.entries(adapter.databases).map(([engine, d]) => ({ engine, label: d.label }));
  const firstEngine = engineOptions[0]?.engine ?? Object.keys(adapter.databases)[0];
  const specOf = (engine: string): DatabaseEngineSpec | undefined => {
    const fallback = adapter.databases[engine];
    const cap = offered.find((d) => d.engine === engine);
    if (!cap && !fallback) return undefined;
    return {
      label: cap?.label ?? fallback?.label ?? engine,
      mark: fallback?.mark,
      versions: cap?.versions ?? fallback?.versions ?? [],
      instanceClasses: cap?.instanceClasses ?? fallback?.instanceClasses ?? [],
      storage: fallback?.storage ?? true,
    };
  };
  const [databases, setDatabases] = useState<ManagedDatabase[]>([]);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<DatabaseCreate>(() => blankForm(firstEngine, adapter.databases[firstEngine]));
  const supported = providers.find((p) => p.id === adapter.id)?.compute.find((c) => c.id === computeType)?.databases ?? computeSupportsDatabases(computeType);
  const [deleteTarget, setDeleteTarget] = useState<ManagedDatabase | null>(null);
  const [confirmName, setConfirmName] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [refreshDialog, setRefreshDialog] = useState<{ open: boolean; deniedActions?: string[] }>({ open: false });

  const load = async () => {
    try {
      const data = await databaseApi.list(infraId);
      setDatabases(data);
    } catch {
    } finally {
      setLoading(false);
    }
  };

  const hasInFlight = useRef(false);
  useEffect(() => {
    hasInFlight.current = databases.some((d) => IN_FLIGHT.includes(d.status));
  }, [databases]);

  useEffect(() => {
    load();
    const interval = setInterval(() => {
      if (hasInFlight.current) load();
    }, simulated ? 2000 : 5000);
    return () => clearInterval(interval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [infraId, simulated]);

  const handleEngineChange = (engine: DatabaseEngine) => {
    setForm({ ...blankForm(engine, specOf(engine)), name: form.name });
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    try {
      await databaseApi.create(infraId, form);
      toast.success('Database queued for provisioning');
      setCreateOpen(false);
      setForm(blankForm(firstEngine, specOf(firstEngine)));
      await load();
    } catch (error: unknown) {
      const err = error as { response?: { status?: number; data?: { error?: string; code?: string; denied_actions?: string[] } } };
      if (err.response?.status === 422 && err.response.data?.code === 'policy_refresh_required') {
        setCreateOpen(false);
        setRefreshDialog({ open: true, deniedActions: err.response.data.denied_actions });
        return;
      }
      toast.error(err.response?.data?.error || 'Failed to create database');
    } finally {
      setCreating(false);
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await databaseApi.delete(infraId, deleteTarget.id, confirmName);
      toast.success('Database deletion queued');
      setDeleteTarget(null);
      setConfirmName('');
      await load();
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to delete database');
    } finally {
      setDeleting(false);
    }
  };

  if (loading) return <Skeleton className="h-24 w-full" />;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold text-foreground">
          Databases <span className="font-normal text-muted-foreground">{databases.length}</span>
        </h2>
        {supported && environmentActive && canManage && (
          <Button size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="size-3.5" /> New database
          </Button>
        )}
      </div>

      {databases.length === 0 ? (
        <EmptyState
          className={supported && environmentActive ? undefined : 'py-8'}
          icon={DatabaseIcon}
          title="No databases yet"
          description={
            !supported
              ? `Databases aren’t available on ${computeLabel(computeType)} infrastructures yet.`
              : environmentActive
              ? `Launchpad can create ${engineOptions.map((o) => o.label).join(', ')} inside this ${adapter.accountNoun}.`
              : 'Databases can be created once this infrastructure is Active.'
          }
          action={
            supported && canManage ? (
              <Button
                size="sm"
                disabled={!environmentActive}
                title={environmentActive ? undefined : 'Available once this infrastructure is Active'}
                onClick={() => setCreateOpen(true)}
              >
                <Plus className="size-3.5" /> Create a database
              </Button>
            ) : undefined
          }
        />
      ) : (
        <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
          {databases.map((db) => (
            <li key={db.id} className="relative space-y-1.5 px-4 py-3">
              <StatusRail status={db.status} />
              <div className="flex items-center justify-between gap-3">
                <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
                  {specOf(db.engine)?.mark ? (
                    <BrandMarkIcon mark={specOf(db.engine)!.mark!} size={16} />
                  ) : (
                    <DatabaseIcon className="size-3.5 shrink-0 text-muted-foreground" />
                  )}
                  <span className="truncate text-sm font-medium text-foreground">{db.name}</span>
                  <span className="text-xs text-muted-foreground">{specOf(db.engine)?.label ?? db.engine}</span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {db.engine_version} · {db.instance_class}
                    {db.allocated_storage != null && ` · ${db.allocated_storage} GB`}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-3">
                  <StatusBadge status={db.status} />
                  {canManage && !IN_FLIGHT.includes(db.status) && db.status !== 'DELETED' && (
                    <button
                      aria-label={`Delete ${db.name}`}
                      onClick={() => { setDeleteTarget(db); setConfirmName(''); }}
                      className="rounded-sm text-muted-foreground transition-colors hover:text-destructive"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  )}
                </div>
              </div>
              {db.host && <p className="truncate font-mono text-xs text-muted-foreground">{db.host}:{db.port}</p>}
              {db.secret_arn && (
                <p className="truncate font-mono text-xs text-muted-foreground" title={db.secret_arn}>
                  Secret: {db.secret_arn}
                </p>
              )}
              {IN_FLIGHT.includes(db.status) && (
                <p className="text-xs text-muted-foreground">{(simulated ? SIMULATED_HINT : IN_FLIGHT_HINT)[db.status]}</p>
              )}
              {db.error_message && db.status === 'ERROR' && (
                <p className="text-xs text-destructive">{db.error_message}</p>
              )}
            </li>
          ))}
        </ul>
      )}

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="text-base font-semibold">New database</DialogTitle>
          </DialogHeader>
          <form onSubmit={handleCreate} className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="db-name">Name</Label>
              <Input id="db-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="primary-db" pattern="[a-z][a-z0-9\-]{2,30}" title="3 to 31 characters: lowercase letters, digits and hyphens, starting with a letter" required className="font-mono" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="db-engine">Engine</Label>
              <Select value={form.engine} onValueChange={(v) => handleEngineChange(v as DatabaseEngine)}>
                <SelectTrigger id="db-engine" className="w-full">
                  <SelectValue>{engineOptions.find((o) => o.engine === form.engine)?.label ?? form.engine}</SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {engineOptions.map((o) => (
                    <SelectItem key={o.engine} value={o.engine}>{o.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="db-version">Version</Label>
                <Select value={form.engine_version} onValueChange={(v) => v && setForm({ ...form, engine_version: v })}>
                  <SelectTrigger id="db-version" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {(specOf(form.engine)?.versions ?? []).map((v) => (
                      <SelectItem key={v} value={v}>{v}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="db-instance">Instance class</Label>
                <Select value={form.instance_class} onValueChange={(v) => v && setForm({ ...form, instance_class: v })}>
                  <SelectTrigger id="db-instance" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {(specOf(form.engine)?.instanceClasses ?? []).map((v) => (
                      <SelectItem key={v} value={v} className="font-mono">{v}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            {specOf(form.engine)?.storage && (
              <div className="space-y-1.5">
                <Label htmlFor="db-storage">Storage (GB)</Label>
                <Input id="db-storage" type="number" min={20} max={1000} value={form.allocated_storage ?? 20}
                  onChange={(e) => setForm({ ...form, allocated_storage: Number(e.target.value) })}
                  className="font-mono" required />
              </div>
            )}
            <Button type="submit" disabled={creating} className="w-full mt-1">
              {creating ? 'Creating…' : 'Create database'}
            </Button>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={!!deleteTarget} onOpenChange={(o) => { if (!o) setDeleteTarget(null); }}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle className="text-base font-semibold">Delete database</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            Type <span className="font-mono text-foreground">{deleteTarget?.name}</span> to confirm. Launchpad takes a final
            snapshot before it destroys the database.
          </p>
          <div className="space-y-1.5">
            <Label htmlFor="db-confirm">Database name</Label>
            <Input id="db-confirm" value={confirmName} onChange={(e) => setConfirmName(e.target.value)}
              placeholder={deleteTarget?.name} className="font-mono" autoComplete="off" />
          </div>
          <div className="flex gap-2 justify-end mt-2">
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button variant="destructive" onClick={handleDelete} disabled={deleting || confirmName !== deleteTarget?.name}>
              {deleting ? 'Deleting…' : 'Delete'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <PolicyRefreshDialog
        open={refreshDialog.open}
        onOpenChange={(open) => setRefreshDialog({ open })}
        infraId={infraId}
        cloudProvider={cloudProvider}
        deniedActions={refreshDialog.deniedActions}
      />
    </div>
  );
}
