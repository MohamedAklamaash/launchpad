import { Input } from '@/components/ui/input';
import { Field } from './field';

export function AccountStep({ name, code, set }: { name: string; code: string; set: (k: string, v: string | number) => void }) {
  return (
    <div className="space-y-4">
      <Field id="infra-name" label="Name" hint="For example production or staging">
        <Input id="infra-name" value={name} onChange={(e) => set('name', e.target.value)}
          placeholder="production" autoFocus />
      </Field>
      <Field id="infra-code" label="AWS account ID" hint="12 digits">
        <Input id="infra-code" value={code} onChange={(e) => set('code', e.target.value)}
          placeholder="123456789012" maxLength={12} inputMode="numeric" className="font-mono" />
      </Field>
    </div>
  );
}
