import { Check, Circle } from 'lucide-react';
import { checkPassword, firstFailedRule } from '@/lib/password-policy';

export function PasswordHint({
  password,
  email,
  name,
}: {
  password: string;
  email?: string;
  name?: string;
}) {
  const checks = checkPassword(password, { email, name });
  const failed = firstFailedRule(checks, password);
  return (
    <div className="space-y-1.5" aria-live="polite">
      <ul className="space-y-1 text-xs text-muted-foreground">
        {checks.map((c) => (
          <li key={c.id} className="flex items-center gap-1.5">
            {password && c.ok ? (
              <Check className="size-3 text-success" aria-hidden="true" />
            ) : (
              <Circle className="size-3" aria-hidden="true" />
            )}
            {c.label}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <Circle className="size-3" aria-hidden="true" />
          Not a commonly used password (checked when you save)
        </li>
      </ul>
      {failed && (
        <p role="alert" className="text-xs text-destructive">
          {failed}
        </p>
      )}
    </div>
  );
}
