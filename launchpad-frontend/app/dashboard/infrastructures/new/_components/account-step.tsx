import { Input } from '@/components/ui/input';
import { Field, fieldErrorId } from './field';

export function AccountStep({ name, code, codeInvalid, set }: { name: string; code: string; codeInvalid: boolean; set: (k: string, v: string | number) => void }) {
  return (
    <div className="space-y-4">
      <Field id="infra-name" label="Name" hint="For example production or staging">
        <Input id="infra-name" value={name} onChange={(e) => set('name', e.target.value)}
          placeholder="production" autoFocus />
      </Field>
      <Field id="infra-code" label="AWS account ID" hint="12 digits" error={codeInvalid ? 'Enter the 12-digit account ID, numbers only.' : undefined}>
        <Input id="infra-code" value={code} onChange={(e) => set('code', e.target.value)}
          placeholder="123456789012" maxLength={12} inputMode="numeric" className="font-mono"
          aria-invalid={codeInvalid || undefined} aria-describedby={codeInvalid ? fieldErrorId('infra-code') : undefined} />
      </Field>
    </div>
  );
}
