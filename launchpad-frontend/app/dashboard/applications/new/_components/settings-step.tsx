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
import { CPU_MEMORY_MAP, EKS_CPU_MAX, EKS_CPU_MIN, EKS_MEMORY_MAX, EKS_MEMORY_MIN, SIZE_PRESETS, presetFor, type SizePresetId } from '../_lib/constants';
import { NewApplicationForm, SetFormField } from '../_lib/types';

interface Props {
  form: NewApplicationForm;
  set: SetFormField;
  infrastructures: Infrastructure[];
  infraName?: string;
  onSelectInfra: (id: string) => void;
  nameInvalid: boolean;
  rangeSizing: boolean;
  customSize: boolean;
  onPreset: (id: SizePresetId) => void;
  envVars: Array<{ key: string; value: string }>;
  onEnvVarsChange: (envVars: Array<{ key: string; value: string }>) => void;
}

export function SettingsStep({
  form, set, infrastructures, infraName, onSelectInfra, nameInvalid, rangeSizing, customSize, onPreset, envVars, onEnvVarsChange,
}: Props) {
  const [nameLowercased, setNameLowercased] = useState(false);
  const preset = customSize ? 'custom' : presetFor(form.alloted_cpu, form.alloted_memory);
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

      <div className="space-y-1.5">
        <span id="size-label" className="text-xs font-medium text-foreground/90">Size</span>
        <ChoiceGroup labelledBy="size-label" columns={3}>
          {SIZE_PRESETS.map((p) => (
            <ChoiceCard
              key={p.id}
              selected={preset === p.id}
              onSelect={() => onPreset(p.id)}
              title={p.label}
              recommended={p.id === 'small'}
              meta={<span className="font-mono">{p.cpu} vCPU · {p.memory} GB</span>}
              description={p.blurb}
            />
          ))}
        </ChoiceGroup>
        <button type="button" onClick={() => onPreset('custom')} className="rounded-sm pt-1 text-xs text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60" aria-pressed={preset === 'custom'}>
          {preset === 'custom' ? 'Custom size' : 'Set a custom size'}
        </button>
        {preset === 'custom' && (
          <div className="grid gap-4 pt-2 sm:grid-cols-2">
            {rangeSizing ? (
              <>
                <Field id="app-cpu" label="CPU" hint={`${EKS_CPU_MIN} to ${EKS_CPU_MAX} vCPU`}>
                  <Input id="app-cpu" type="number" step="0.25" min={EKS_CPU_MIN} max={EKS_CPU_MAX}
                    value={Number.isNaN(form.alloted_cpu) ? '' : form.alloted_cpu}
                    onChange={(e) => set('alloted_cpu', e.target.value === '' ? NaN : parseFloat(e.target.value))}
                    className="font-mono" aria-describedby={fieldHintId('app-cpu')} />
                </Field>
                <Field id="app-memory" label="Memory" hint={`${EKS_MEMORY_MIN} to ${EKS_MEMORY_MAX} GB`}>
                  <Input id="app-memory" type="number" step="0.5" min={EKS_MEMORY_MIN} max={EKS_MEMORY_MAX}
                    value={Number.isNaN(form.alloted_memory) ? '' : form.alloted_memory}
                    onChange={(e) => set('alloted_memory', e.target.value === '' ? NaN : parseFloat(e.target.value))}
                    className="font-mono" aria-describedby={fieldHintId('app-memory')} />
                </Field>
              </>
            ) : (
              <>
                <Field id="app-cpu" label="CPU">
                  <Select value={String(form.alloted_cpu)} onValueChange={(v) => {
                    if (!v) return;
                    const cpu = parseFloat(v);
                    set('alloted_cpu', cpu);
                    set('alloted_memory', CPU_MEMORY_MAP[cpu][0]);
                  }}>
                    <SelectTrigger id="app-cpu" className="w-full font-mono"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {Object.keys(CPU_MEMORY_MAP).map((c) => (
                        <SelectItem key={c} value={c} className="font-mono">{c} vCPU</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
                <Field id="app-memory" label="Memory">
                  <Select value={String(form.alloted_memory)} onValueChange={(v) => v && set('alloted_memory', parseFloat(v))}>
                    <SelectTrigger id="app-memory" className="w-full font-mono"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {(CPU_MEMORY_MAP[form.alloted_cpu] ?? []).map((m) => (
                        <SelectItem key={m} value={String(m)} className="font-mono">{m} GB</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
              </>
            )}
          </div>
        )}
      </div>

      <Field id="app-description" label="Description" optional>
        <Textarea id="app-description" value={form.description} onChange={(e) => set('description', e.target.value)}
          placeholder="What this app is, for your teammates" rows={2} className="resize-none" />
      </Field>

      <EnvEditor envs={envVars.map(({ key, value }) => [key, value] as [string, string])} onChange={(rows) => onEnvVarsChange(rows.map(([key, value]) => ({ key, value })))} />
    </div>
  );
}
