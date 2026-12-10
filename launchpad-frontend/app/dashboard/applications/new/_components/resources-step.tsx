'use client';

import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { CPU_MEMORY_MAP, EKS_CPU_MAX, EKS_CPU_MIN, EKS_MEMORY_MAX, EKS_MEMORY_MIN } from '../_lib/constants';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { Field, fieldErrorId } from './field';

interface Props {
  form: NewApplicationForm;
  set: SetFormField;
  rangeSizing: boolean;
  portInvalid: boolean;
}

export function ResourcesStep({ form, set, rangeSizing, portInvalid }: Props) {
  return (
    <div className="space-y-4">
      <Field id="app-port" label="Port" error={portInvalid ? 'Use a port from 1024 to 65535.' : undefined}>
        <Input id="app-port" type="number" value={Number.isNaN(form.port) ? '' : form.port}
          onChange={(e) => set('port', e.target.value === '' ? NaN : parseInt(e.target.value, 10))}
          min={1024} max={65535} className="font-mono"
          aria-invalid={portInvalid || undefined} aria-describedby={portInvalid ? fieldErrorId('app-port') : undefined} />
      </Field>
      {rangeSizing ? (
        <>
          <Field id="app-cpu" label="CPU" hint={`${EKS_CPU_MIN} - ${EKS_CPU_MAX} vCPU`}>
            <Input id="app-cpu" type="number" step="0.25" min={EKS_CPU_MIN} max={EKS_CPU_MAX}
              value={Number.isNaN(form.alloted_cpu) ? '' : form.alloted_cpu}
              onChange={(e) => set('alloted_cpu', e.target.value === '' ? NaN : parseFloat(e.target.value))}
              className="font-mono" />
          </Field>
          <Field id="app-memory" label="Memory" hint={`${EKS_MEMORY_MIN} - ${EKS_MEMORY_MAX} GB`}>
            <Input id="app-memory" type="number" step="0.5" min={EKS_MEMORY_MIN} max={EKS_MEMORY_MAX}
              value={Number.isNaN(form.alloted_memory) ? '' : form.alloted_memory}
              onChange={(e) => set('alloted_memory', e.target.value === '' ? NaN : parseFloat(e.target.value))}
              className="font-mono" />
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
  );
}
