import { checkPassword, firstFailedRule } from '@/lib/password-policy';

const Mark = ({ ok }: { ok: boolean }) => (
  <span aria-hidden="true" className={ok ? 'text-success' : undefined}>
    {ok ? '\u2713' : '\u25CB'}
  </span>
);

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
            <Mark ok={!!password && c.ok} />
            {c.label}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <Mark ok={false} />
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
