'use client';

import { useState } from 'react';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { EnvEditor } from '@/components/env-editor';
import { InfraMeta } from '@/components/infra-meta';
import { Infrastructure } from '@/types/infrastructure';
import type { MachineSizeSpec } from '@/lib/providers/types';
import type { JobFormFields, KindOption, PreviewState } from '@/lib/jobs';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { JobFields } from './job-fields';

interface Props {
  form: NewApplicationForm;
  set: SetFormField;
  infrastructures: Infrastructure[];
  infraName?: string;
  onSelectInfra: (id: string) => void;
  nameInvalid: boolean;
  machineSizes: MachineSizeSpec[];
  machineSize: string;
  envVars: Array<{ key: string; value: string }>;
  onEnvVarsChange: (envVars: Array<{ key: string; value: string }>) => void;
  kindOptions: KindOption[];
  job: JobFormFields;
  onJobChange: (patch: Partial<JobFormFields>) => void;
  preview: PreviewState;
}

export function SettingsStep({
  form, set, infrastructures, infraName, onSelectInfra, nameInvalid, machineSizes, machineSize, envVars, onEnvVarsChange,
  kindOptions, job, onJobChange, preview,
}: Props) {
  const [nameLowercased, setNameLowercased] = useState(false);
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="app-infrastructure" label="Infrastructure" hint={infrastructures.length === 1 ? 'Your only active one' : undefined}>
          <Select value={form.infrastructure_id} onValueChange={(v) => v && onSelectInfra(v)} required>
            <SelectTrigger id="app-infrastructure" className="w-full"><SelectValue placeholder="Select infrastructure">{infraName}</SelectValue></SelectTrigger>
            <SelectContent>
              {infrastructures.map((i) => (
                <SelectItem key={i.id} value={i.id}>
                  <span className="flex items-center gap-2">{i.name} <InfraMeta infra={i} showRegion={false} /></span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field id="app-app-name" label="App name" hint={nameLowercased ? 'Lowercased for you' : 'Lowercase, hyphens'}
          error={nameInvalid ? 'Use lowercase letters, numbers and hyphens.' : undefined} fix={nameInvalid ? 'Start and end with a letter or number.' : undefined}>
          <Input id="app-app-name" value={form.name} onChange={(e) => { const raw = e.target.value; setNameLowercased(raw !== raw.toLowerCase()); set('name', raw.toLowerCase()); }}
            placeholder="my-app" pattern="[a-z0-9]([a-z0-9\-]*[a-z0-9])?" required className="font-mono"
            aria-invalid={nameInvalid || undefined} aria-describedby={nameInvalid ? fieldErrorId('app-app-name') : fieldHintId('app-app-name')} />
        </Field>
      </div>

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

      <EnvEditor envs={envVars.map(({ key, value }) => [key, value] as [string, string])} onChange={(rows) => onEnvVarsChange(rows.map(([key, value]) => ({ key, value })))} />
    </div>
  );
}
