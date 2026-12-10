'use client';

import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Infrastructure } from '@/types/infrastructure';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { Field } from './field';

interface Props {
  form: NewApplicationForm;
  set: SetFormField;
  infrastructures: Infrastructure[];
  infraName?: string;
  onSelectInfra: (id: string) => void;
}

export function GeneralStep({ form, set, infrastructures, infraName, onSelectInfra }: Props) {
  return (
    <div className="space-y-4">
      <Field id="app-infrastructure" label="Infrastructure">
        <Select value={form.infrastructure_id} onValueChange={(v) => v && onSelectInfra(v)} required>
          <SelectTrigger id="app-infrastructure" className="w-full"><SelectValue placeholder="Select infrastructure">{infraName}</SelectValue></SelectTrigger>
          <SelectContent>
            {infrastructures.map((i) => (
              <SelectItem key={i.id} value={i.id}>{i.name}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      <Field id="app-app-name" label="App Name" hint="lowercase, hyphens only">
        <Input id="app-app-name" value={form.name} onChange={(e) => set('name', e.target.value.toLowerCase())}
          placeholder="my-app" pattern="[a-z0-9]([a-z0-9\-]*[a-z0-9])?" required className="font-mono" />
      </Field>
      <Field id="app-description" label="Description">
        <Textarea id="app-description" value={form.description} onChange={(e) => set('description', e.target.value)}
          placeholder="Optional description" rows={2}
          className="resize-none" />
      </Field>
    </div>
  );
}
