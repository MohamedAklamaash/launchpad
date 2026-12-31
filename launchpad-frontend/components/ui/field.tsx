import { Label } from '@/components/ui/label';
import { cn } from '@/lib/utils';

export function fieldErrorId(id: string) {
  return `${id}-error`;
}

export function fieldHintId(id: string) {
  return `${id}-hint`;
}

export function Field({
  id,
  label,
  hint,
  error,
  fix,
  optional,
  children,
  className,
}: {
  id: string;
  label: string;
  hint?: React.ReactNode;
  error?: string;
  fix?: React.ReactNode;
  optional?: boolean;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('space-y-1.5', className)}>
      <div className="flex items-baseline justify-between gap-3">
        <Label htmlFor={id}>
          {label}
          {optional && <span className="font-normal text-muted-foreground">Optional</span>}
        </Label>
        {hint && (
          <span id={fieldHintId(id)} className="text-xs text-muted-foreground">
            {hint}
          </span>
        )}
      </div>
      {children}
      {error && (
        <p id={fieldErrorId(id)} className="text-xs text-destructive" aria-live="polite">
          {error}
          {fix && <span className="text-muted-foreground"> {fix}</span>}
        </p>
      )}
    </div>
  );
}
