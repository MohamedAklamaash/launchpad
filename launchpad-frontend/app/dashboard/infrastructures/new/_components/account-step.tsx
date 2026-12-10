import { Input } from '@/components/ui/input';
import { PROVIDER_META } from '@/lib/cloud-providers';
import type { CloudProvider } from '@/types/infrastructure';
import { Field, fieldErrorId } from './field';

export function AccountStep({
  provider,
  name,
  code,
  codeInvalid,
  set,
}: {
  provider: CloudProvider;
  name: string;
  code: string;
  codeInvalid: boolean;
  set: (k: string, v: string | number) => void;
}) {
  const m = PROVIDER_META[provider];
  return (
    <div className="space-y-4">
      <Field id="infra-name" label="Name" hint="For example production or staging">
        <Input id="infra-name" value={name} onChange={(e) => set('name', e.target.value)} placeholder="production" />
      </Field>
      <Field id="infra-code" label={m.idLabel} hint={m.idHint} error={codeInvalid ? m.idError : undefined}>
        <Input
          id="infra-code"
          value={code}
          onChange={(e) => set('code', e.target.value.trim())}
          placeholder={m.idPlaceholder}
          maxLength={provider === 'aws' ? 12 : provider === 'gcp' ? 30 : 36}
          inputMode={provider === 'aws' ? 'numeric' : 'text'}
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          aria-invalid={codeInvalid || undefined}
          aria-describedby={codeInvalid ? fieldErrorId('infra-code') : undefined}
        />
      </Field>
    </div>
  );
}
