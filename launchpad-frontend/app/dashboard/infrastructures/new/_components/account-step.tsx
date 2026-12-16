import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { adapterFor } from '@/lib/providers';
import type { CloudProvider } from '@/types/infrastructure';
import { RegionDropdown } from '../_lib/use-region-dropdown';
import { RegionField } from './region-field';

export function AccountStep({
  provider,
  name,
  code,
  codeInvalid,
  region,
  set,
}: {
  provider: CloudProvider;
  name: string;
  code: string;
  codeInvalid: boolean;
  /** Absent for providers without regions (a cluster you bring). */
  region?: { dropdown: RegionDropdown; selected: string; selectedLabel: string };
  set: (k: string, v: string | number) => void;
}) {
  const m = adapterFor(provider);
  return (
    <div className="space-y-4">
      <Field id="infra-name" label="Name" hint="For example production or staging">
        <Input id="infra-name" value={name} onChange={(e) => set('name', e.target.value)} placeholder="production" aria-describedby={fieldHintId('infra-name')} />
      </Field>
      <Field id="infra-code" label={m.idLabel} hint={m.idHint} error={codeInvalid ? m.idError : undefined} fix={codeInvalid ? m.idWhere : undefined}>
        <Input
          id="infra-code"
          value={code}
          onChange={(e) => set('code', e.target.value.trim())}
          placeholder={m.idPlaceholder}
          maxLength={m.idMaxLength}
          inputMode={m.idInputMode}
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          aria-invalid={codeInvalid || undefined}
          aria-describedby={codeInvalid ? fieldErrorId('infra-code') : fieldHintId('infra-code')}
        />
        {!codeInvalid && m.idWhere && <p className="text-xs text-muted-foreground">{m.idWhere}</p>}
      </Field>
      {region && <RegionField dropdown={region.dropdown} selectedRegion={region.selected} selectedRegionLabel={region.selectedLabel} set={set} />}
    </div>
  );
}
