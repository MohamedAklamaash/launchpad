import { cn } from '@/lib/utils';

export interface SegmentedOption<T extends string | number> {
  value: T;
  label: string;
}

export function Segmented<T extends string | number>({
  label,
  options,
  value,
  onChange,
  disabled,
}: {
  label: string;
  options: SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="flex gap-0.5 rounded-md border border-border bg-surface-1 p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          disabled={disabled}
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            'inline-flex h-6 items-center rounded-sm px-2 font-mono text-xs text-muted-foreground outline-none transition-[color,background-color,box-shadow] duration-(--duration-fast) hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60 disabled:cursor-not-allowed disabled:opacity-40',
            'aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-raised',
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
