import { cn } from '@/lib/utils';

/** Group of mutually exclusive cards. Buttons with `aria-pressed`, not radios (e2e/SELECTORS.md). */
export function ChoiceGroup({
  label,
  labelledBy,
  columns = 1,
  className,
  children,
}: {
  label?: string;
  labelledBy?: string;
  columns?: 1 | 2 | 3;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div
      role="group"
      aria-label={labelledBy ? undefined : label}
      aria-labelledby={labelledBy}
      className={cn('grid gap-2', columns === 2 && 'sm:grid-cols-2', columns === 3 && 'sm:grid-cols-3', className)}
    >
      {children}
    </div>
  );
}

export function RecommendedChip({ className }: { className?: string }) {
  return (
    <span className={cn('rounded-sm border border-success/40 bg-success-soft px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-success', className)}>
      Recommended
    </span>
  );
}

/**
 * One option in a ChoiceGroup. The title comes first in DOM order so the accessible name starts
 * with it; chips, eyebrow and meta follow. `description` is one plain-words line.
 */
export function ChoiceCard({
  selected,
  onSelect,
  title,
  description,
  eyebrow,
  meta,
  recommended,
  chip,
  mark,
  disabled,
  disabledReason,
  className,
}: {
  selected: boolean;
  onSelect: () => void;
  title: string;
  description?: React.ReactNode;
  /** Small line above the title, for the kind of thing this is ("Containers"). */
  eyebrow?: string;
  /** Right-aligned slot: a cost line, "Can't be changed later", a region id. */
  meta?: React.ReactNode;
  recommended?: boolean;
  /** Status chip rendered after the title (Preview, Beta). */
  chip?: React.ReactNode;
  mark?: React.ReactNode;
  disabled?: boolean;
  disabledReason?: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      aria-pressed={selected}
      onClick={onSelect}
      className={cn(
        'group/choice flex w-full items-start gap-3 rounded-md border px-3 py-3 text-left outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/60',
        selected ? 'border-brand bg-brand-soft ring-1 ring-brand' : 'border-border hover:border-hairline-strong hover:bg-surface-1',
        disabled && 'cursor-not-allowed opacity-60 hover:border-border hover:bg-transparent',
        className,
      )}
    >
      {mark && <span className="mt-0.5 shrink-0">{mark}</span>}
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-sm font-medium text-foreground">{title}</span>
          {recommended && <RecommendedChip />}
          {chip}
          {eyebrow && <span className="font-mono text-2xs text-muted-foreground">{eyebrow}</span>}
          {meta && <span className="ml-auto text-xs text-muted-foreground tabular">{meta}</span>}
        </span>
        {(disabled && disabledReason) || description ? (
          <span className="mt-0.5 block text-xs text-muted-foreground">{disabled && disabledReason ? disabledReason : description}</span>
        ) : null}
      </span>
    </button>
  );
}
