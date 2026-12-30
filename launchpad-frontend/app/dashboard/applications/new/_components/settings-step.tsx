'use client';

import { useEffect, useState } from 'react';
import { Textarea } from '@/components/ui/textarea';
import { Field } from '@/components/ui/field';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { EnvEditor } from '@/components/env-editor';
import { databaseApi } from '@/lib/api/databases';
import { computeSupportsDatabases } from '@/lib/cloud-providers';
import type { EnvRow } from '@/lib/env-text';
import type { MachineSizeSpec } from '@/lib/providers/types';
import type { JobFormFields, KindOption, PreviewState } from '@/lib/jobs';
import { previewCostCopy } from '@/lib/pr-previews';
import type { ManagedDatabase } from '@/types/database';
import type { Infrastructure } from '@/types/infrastructure';
import type { NewApplicationForm, SetFormField } from '../_lib/types';
import type { Extras } from '../_lib/use-new-app';
import { JobFields } from './job-fields';
import { SwitchRow } from './switch-row';

interface Props {
  form: NewApplicationForm;
  set: SetFormField;
  infra?: Infrastructure;
  machineSizes: MachineSizeSpec[];
  machineSize: string;
  envRows: EnvRow[];
  needed: string[];
  onEnvRowsChange: (rows: EnvRow[]) => void;
  kindOptions: KindOption[];
  job: JobFormFields;
  onJobChange: (patch: Partial<JobFormFields>) => void;
  preview: PreviewState;
  extras: Extras;
  onExtras: (patch: Partial<Extras>) => void;
  previewsAvailable: boolean;
}

function useActiveDatabases(infra?: Infrastructure): ManagedDatabase[] | null {
  const [state, setState] = useState<{ infraId: string; databases: ManagedDatabase[] } | null>(null);
  const infraId = infra?.id;
  const supported = infra ? computeSupportsDatabases(infra.compute_type) : false;
  useEffect(() => {
    if (!infraId || !supported) return;
    let live = true;
    databaseApi.list(infraId)
      .then((list) => live && setState({ infraId, databases: list.filter((d) => d.status === 'ACTIVE') }))
      .catch(() => live && setState({ infraId, databases: [] }));
    return () => {
      live = false;
    };
  }, [infraId, supported]);
  return state && state.infraId === infraId ? state.databases : null;
}

function DatabaseAttach({ databases, selected, onChange }: { databases: ManagedDatabase[]; selected: string[]; onChange: (ids: string[]) => void }) {
  if (databases.length === 0) return <p className="text-xs text-muted-foreground">No database on this account yet. You can add one from the infrastructure page and attach it to the app later.</p>;
  const toggle = (id: string) => onChange(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  return (
    <fieldset className="space-y-1.5">
      <legend className="text-xs font-medium text-foreground/90">Attach a database</legend>
      {databases.map((db) => (
        <label key={db.id} className="flex items-center gap-2 text-sm text-foreground">
          <input type="checkbox" checked={selected.includes(db.id)} onChange={() => toggle(db.id)} className="size-4 accent-[var(--brand)]" />
          <span>{db.name}</span>
          <span className="font-mono text-xs text-muted-foreground">{db.engine}</span>
        </label>
      ))}
      <p className="text-xs text-muted-foreground">Its connection variables are added to the app when it deploys.</p>
    </fieldset>
  );
}

export function SettingsStep({
  form, set, infra, machineSizes, machineSize, envRows, needed, onEnvRowsChange, kindOptions, job, onJobChange, preview, extras, onExtras, previewsAvailable,
}: Props) {
  const databases = useActiveDatabases(infra);
  return (
    <div className="space-y-5">
      <JobFields options={kindOptions} job={job} onChange={onJobChange} preview={preview} />

      {machineSizes.length > 0 && (
        <div className="space-y-1.5">
          <span id="size-label" className="text-xs font-medium text-foreground/90">Machine size</span>
          <ChoiceGroup labelledBy="size-label" columns={2}>
            {machineSizes.map((m, i) => (
              <ChoiceCard
                key={m.id}
                selected={machineSize === m.id}
                onSelect={() => set('machine_size', m.id)}
                title={m.id}
                recommended={i === 0}
                meta={<span className="font-mono">{m.vcpu} vCPU · {m.memoryGb} GB</span>}
              />
            ))}
          </ChoiceGroup>
        </div>
      )}

      <Field id="app-description" label="Description" optional>
        <Textarea id="app-description" value={form.description} onChange={(e) => set('description', e.target.value)}
          placeholder="What this app is, for your teammates" rows={2} className="resize-none" />
      </Field>

      <EnvEditor envs={envRows} onChange={onEnvRowsChange} needed={needed} />

      {databases && <DatabaseAttach databases={databases} selected={extras.databaseIds} onChange={(databaseIds) => onExtras({ databaseIds })} />}

      {previewsAvailable && (
        <SwitchRow id="previews" label="Deploy pull request previews" checked={extras.previews} onChange={(previews) => onExtras({ previews })}
          note={previewCostCopy(3)} />
      )}
    </div>
  );
}
