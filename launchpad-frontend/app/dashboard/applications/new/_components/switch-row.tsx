import { cn } from '@/lib/utils';

/** A labelled on/off setting: the whole row is one switch, the note under it says what happens either way. */
export function SwitchRow({ id, label, note, checked, onChange, disabled }: {
  id: string; label: string; note: React.ReactNode; checked: boolean; onChange: (next: boolean) => void; disabled?: boolean;
}) {
  return (
    <div className="flex items-start gap-3">
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={`${id}-label`}
        aria-describedby={`${id}-note`}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={cn(
          'relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/60 disabled:opacity-50',
          checked ? 'border-brand bg-brand' : 'bg-surface-2',
        )}
      >
        <span aria-hidden="true" className={cn('size-3.5 rounded-full bg-background shadow-sm transition-transform motion-reduce:transition-none', checked ? 'translate-x-[1.125rem]' : 'translate-x-0.5')} />
      </button>
      <div className="min-w-0">
        <p id={`${id}-label`} className="text-sm font-medium text-foreground">{label}</p>
        <p id={`${id}-note`} className="mt-0.5 text-xs text-muted-foreground">{note}</p>
      </div>
    </div>
  );
}
