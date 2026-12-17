import { Input } from '@/components/ui/input';
import { Pencil } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Infrastructure } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
import { computeLabel, regionOf, statusOf } from '@/lib/cloud-providers';
import { SettingsGroup } from './settings-primitives';

const STATUS_SUFFIX = { ga: '', beta: ' (Beta)', preview: ' (Preview)' } as const;

type DetailsGroupProps = {
  infra: Infrastructure;
  isOwner: boolean;
  editingName: boolean;
  setEditingName: (editing: boolean) => void;
  infraName: string;
  setInfraName: (name: string) => void;
  savingName: boolean;
  onRename: () => void;
};

export function DetailsGroup({ infra, isOwner, editingName, setEditingName, infraName, setInfraName, savingName, onRename }: DetailsGroupProps) {
  return (
    <SettingsGroup title="Details">
      <div className="divide-y divide-border rounded-lg border border-border bg-surface-1">
        {[
          { label: 'ID', value: infra.id, mono: true },
          { label: 'Provider', value: `${adapterFor(infra.cloud_provider).label}${STATUS_SUFFIX[statusOf(infra)]}` },
          { label: adapterFor(infra.cloud_provider).idLabel, value: infra.code, mono: true },
          { label: 'Compute', value: computeLabel(infra.compute_type) },
          { label: 'Region', value: regionOf(infra) ?? 'Not set', mono: true },
          { label: 'Status', value: infra.status },
          { label: 'Max CPU', value: `${infra.max_cpu} vCPU` },
          { label: 'Max memory', value: `${infra.max_memory} GB` },
          { label: 'Cloud access', value: infra.is_cloud_authenticated ? 'Connected' : 'Not connected' },
          { label: 'Created', value: new Date(infra.created_at).toLocaleDateString() },
        ].map(({ label, value, mono }) => (
          <div key={label} className="flex items-center justify-between gap-4 px-4 py-2.5">
            <span className="text-xs text-muted-foreground">{label}</span>
            <span className={cn('max-w-[240px] truncate text-xs text-foreground', mono && 'font-mono')}>{value}</span>
          </div>
        ))}
        <div className="flex items-center justify-between gap-4 px-4 py-2.5">
          <span className="text-xs text-muted-foreground">Name</span>
          {isOwner && editingName ? (
            <div className="flex items-center gap-2">
              <Input value={infraName} onChange={(e) => setInfraName(e.target.value)}
                aria-label="Infrastructure name"
                onKeyDown={(e) => { if (e.key === 'Enter') onRename(); if (e.key === 'Escape') setEditingName(false); }}
                className="h-7 w-36 text-xs" autoFocus />
              <button onClick={onRename} disabled={savingName}
                className="rounded-sm text-xs font-medium text-brand transition-colors hover:underline disabled:opacity-40">
                {savingName ? 'Saving…' : 'Save'}
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <span className="text-xs text-foreground">{infra.name}</span>
              {isOwner && (
                <button aria-label="Rename" onClick={() => { setInfraName(infra.name); setEditingName(true); }}
                  className="rounded-sm text-muted-foreground transition-colors hover:text-foreground">
                  <Pencil className="size-3" />
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </SettingsGroup>
  );
}
