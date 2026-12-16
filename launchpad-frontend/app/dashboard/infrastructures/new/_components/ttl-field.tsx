import { Field, fieldHintId } from '@/components/ui/field';
import { describeHours, TTL_CHOICES } from '@/lib/ttl';

const SELECT_CLASS =
  'h-8 w-full min-w-0 rounded-md border border-input bg-transparent px-2.5 py-1 text-base outline-none transition-colors focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 md:text-sm dark:bg-input/20';

/**
 * Trial mode at create time. `value` null is "not asked for": the server then applies the
 * organization's default if there is one. 0 is an explicit Off that overrides that default.
 */
export function TtlField({
  value,
  orgDefaultHours,
  onChange,
}: {
  value: number | null;
  orgDefaultHours: number | null;
  onChange: (hours: number | null) => void;
}) {
  const hint = orgDefaultHours
    ? 'Everything Launchpad created is deleted then, unless you extend it.'
    : 'Everything Launchpad created is deleted then, unless you extend it.';
  return (
    <Field id="infra-ttl" label="Delete automatically after" optional hint={hint}>
      <select
        id="infra-ttl"
        value={value === null ? '' : String(value)}
        onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
        aria-describedby={fieldHintId('infra-ttl')}
        className={SELECT_CLASS}
      >
        <option value="">{orgDefaultHours ? `Organization default (${describeHours(orgDefaultHours)})` : 'Off'}</option>
        {orgDefaultHours ? <option value="0">Off</option> : null}
        {TTL_CHOICES.map((c) => (
          <option key={c.hours} value={c.hours}>{c.label}</option>
        ))}
      </select>
    </Field>
  );
}
