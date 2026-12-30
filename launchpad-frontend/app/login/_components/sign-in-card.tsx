import { useEffect } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { SourceMark } from '@/components/source-mark';
import { cn } from '@/lib/utils';
import type { ExistingAccountNotice } from '@/lib/login-error';
import type { SignInMethods } from '@/lib/sign-in-methods';
import { AuthSpinner } from './auth-shell';
import { Field } from './field';
import { StepShell } from './step-shell';

const BUTTON_HEIGHT = 'h-11 sm:h-10';

interface Props {
  title: string;
  description: string;
  methods: SignInMethods | null;
  shape: { providers: number; emailSignup: boolean };
  lastUsed: string | null;
  pending: string | null;
  notice: ExistingAccountNotice | null;
  email: string;
  password: string;
  loading: boolean;
  resetRequired: boolean;
  onEmail: (value: string) => void;
  onPassword: (value: string) => void;
  onProvider: (id: string) => void;
  onSubmit: (e: React.FormEvent) => void;
  onForgot: () => void;
  onSignup: () => void;
}

function LastUsed({ id }: { id: string }) {
  return (
    <span id={id} className="rounded-sm border border-border bg-surface-1 px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-muted-foreground">
      Last used
    </span>
  );
}

export function SignInCard({
  title, description, methods, shape, lastUsed, pending, notice, email, password, loading, resetRequired,
  onEmail, onPassword, onProvider, onSubmit, onForgot, onSignup,
}: Props) {
  const ready = methods !== null;
  const canSignUp = ready ? methods.emailSignup : shape.emailSignup;

  useEffect(() => {
    if (!notice || !ready) return;
    document.getElementById(notice.focus === 'email' ? 'email' : `sign-in-${notice.focus}`)?.focus();
  }, [notice, ready]);

  return (
    <StepShell title={title} description={description}>
      <div className="space-y-5">
        {notice && (
          <p role="alert" className="rounded-md border border-warning/40 bg-warning-soft px-3 py-2.5 text-sm text-foreground">
            {notice.message}
          </p>
        )}

        <div className="space-y-2.5" aria-busy={!ready}>
          {ready
            ? methods.methods.map((m) => (
                <div key={m.id} className="relative">
                  <Button
                    id={`sign-in-${m.id}`}
                    type="button"
                    variant="outline"
                    className={cn('w-full justify-start gap-3 px-3.5 text-sm', BUTTON_HEIGHT)}
                    disabled={pending !== null}
                    aria-describedby={lastUsed === m.id ? `last-used-${m.id}` : undefined}
                    onClick={() => onProvider(m.id)}
                  >
                    {pending === m.id ? <AuthSpinner /> : <SourceMark id={m.id} size={18} />}
                    {pending === m.id ? `Opening ${m.label}…` : `Continue with ${m.label}`}
                  </Button>
                  {lastUsed === m.id && (
                    <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2">
                      <LastUsed id={`last-used-${m.id}`} />
                    </span>
                  )}
                </div>
              ))
            : Array.from({ length: shape.providers }, (_, i) => (
                <Skeleton key={i} className={cn('w-full rounded-md', BUTTON_HEIGHT)} />
              ))}
        </div>

        <div className="flex items-center gap-3 text-xs text-muted-foreground" role="separator" aria-label="or">
          <span className="h-px flex-1 bg-border" />
          or
          <span className="h-px flex-1 bg-border" />
        </div>

        <form onSubmit={onSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="email" className="text-sm font-medium leading-none text-foreground">Email</label>
              {lastUsed === 'email' && <LastUsed id="last-used-email" />}
            </div>
            <Input id="email" type="email" value={email} autoComplete="email" placeholder="you@company.com"
              aria-describedby={lastUsed === 'email' ? 'last-used-email' : undefined}
              onChange={(e) => onEmail(e.target.value)} required />
          </div>
          <Field id="password" label="Password">
            <Input id="password" type="password" value={password} autoComplete="current-password"
              onChange={(e) => onPassword(e.target.value)} required />
          </Field>
          {resetRequired && (
            <div role="alert" className="rounded-md border border-warning/30 bg-warning-soft px-3 py-2.5 text-xs text-foreground">
              <p>Your password needs resetting. The old one no longer works.</p>
              <button type="button" onClick={onForgot} className="mt-1 font-medium text-brand underline-offset-2 hover:underline">
                Reset it with a code by email
              </button>
            </div>
          )}
          <Button type="submit" size="lg" disabled={loading || pending !== null} className={cn('w-full', BUTTON_HEIGHT)}>
            {loading ? 'Signing in…' : 'Sign in'}
          </Button>
          <div className="flex flex-col items-center gap-1">
            <button type="button" onClick={onForgot}
              className="rounded-md px-2 py-1 text-xs text-muted-foreground transition-colors hover:text-foreground">
              Forgot your password?
            </button>
            {canSignUp && (ready ? (
              <Button type="button" variant="ghost" size="lg" className="w-full" onClick={onSignup}>
                Create an account
              </Button>
            ) : (
              <div aria-hidden="true" className="h-9" />
            ))}
          </div>
        </form>
      </div>
    </StepShell>
  );
}
