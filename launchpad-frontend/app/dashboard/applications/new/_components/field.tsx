import { Label } from '@/components/ui/label';

export function fieldErrorId(id: string) {
  return `${id}-error`;
}

export function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between">
        <Label htmlFor={id}>{label}</Label>
        {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
      </div>
      {children}
      {error && <p id={fieldErrorId(id)} className="text-xs text-destructive">{error}</p>}
    </div>
  );
}
