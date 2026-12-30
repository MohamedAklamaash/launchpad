'use client';

import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { PasswordHint } from '@/components/auth/password-hint';
import { authApi } from '@/lib/api/auth';
import { describeApiError } from '@/lib/api-error';
import { checkPassword } from '@/lib/password-policy';
import { nameFromEmail, rememberLastUsed } from '@/lib/sign-in-methods';
import { useAuthStore } from '@/lib/store/auth';
import { BackToLogin } from './back-to-login';
import { Field } from './field';
import { StepShell } from './step-shell';

const RESEND_SECONDS = 60;

interface Props {
  initialEmail: string;
  afterLogin: () => string;
  onNavigate: (path: string) => void;
  onBack: () => void;
}

function InlineError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p role="alert" className="rounded-md border border-destructive/30 bg-destructive-soft px-3 py-2 text-xs text-foreground">
      {message}
    </p>
  );
}

export default function SignupSteps({ initialEmail, afterLogin, onNavigate, onBack }: Props) {
  const setAuth = useAuthStore((s) => s.setAuth);
  const [verifying, setVerifying] = useState(false);
  const [email, setEmail] = useState(initialEmail);
  const [otp, setOtp] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [resendIn, setResendIn] = useState(0);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (resendIn <= 0) return;
    const timer = setTimeout(() => setResendIn((n) => n - 1), 1000);
    return () => clearTimeout(timer);
  }, [resendIn]);

  const requestCode = async (): Promise<boolean> => {
    setLoading(true);
    setError(null);
    try {
      await authApi.signup(email.trim(), nameFromEmail(email));
      setResendIn(RESEND_SECONDS);
      return true;
    } catch (err: unknown) {
      const info = describeApiError(err, 'Could not send the code. Try again.');
      setError(info.status === 422 ? 'Enter a valid email address, like you@company.com.' : info.message);
      return false;
    } finally {
      setLoading(false);
    }
  };

  const handleSignup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await requestCode()) {
      setOtp('');
      setVerifying(true);
    }
  };

  const handleResend = async () => {
    if (resendIn > 0 || loading) return;
    if (await requestCode()) toast.info('Requested another code. It can take a minute to arrive.');
  };

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await authApi.verifyOtp(email.trim(), otp.trim(), password);
      setAuth(res.user, res.access_token, res.refresh_token);
      rememberLastUsed('email');
      onNavigate(afterLogin());
    } catch (err: unknown) {
      const info = describeApiError(err, 'That code is wrong or has expired.');
      if (info.status === 429) setError('Too many wrong codes. Send another code and try again.');
      else if (/invalid or expired/i.test(info.message)) {
        setError('That code is wrong or has expired. Check the latest email, or send another code.');
      } else setError(info.message);
    } finally {
      setLoading(false);
    }
  };

  const policyOk = checkPassword(password, { email }).every((c) => c.ok);

  if (verifying) {
    return (
      <StepShell
        title="Check your email"
        description={<>If this address can be used, we sent a 6-digit code to <span className="font-mono text-foreground">{email}</span>. It can take a minute.</>}
      >
        <form onSubmit={handleVerify} className="space-y-4">
          <Field id="signup-otp" label="Code">
            <Input id="signup-otp" value={otp} onChange={(e) => setOtp(e.target.value)} required maxLength={6}
              inputMode="numeric" autoComplete="one-time-code" placeholder="000000" autoFocus
              className="h-10 text-center font-mono text-lg tracking-[0.4em]" />
          </Field>
          <InlineError message={error} />
          <Button type="submit" size="lg" disabled={loading || otp.trim().length !== 6} className="w-full">
            {loading ? 'Creating…' : 'Create account'}
          </Button>
          <button type="button" onClick={handleResend} disabled={resendIn > 0 || loading}
            className="w-full rounded-md py-1 text-xs text-muted-foreground transition-colors enabled:hover:text-foreground disabled:opacity-70">
            {resendIn > 0 ? `Send another code in ${resendIn}s` : 'Send another code'}
          </button>
          <BackToLogin onClick={onBack} />
        </form>
      </StepShell>
    );
  }

  return (
    <StepShell title="Create your account" description="We email a 6-digit code to confirm the address. The account exists only after you enter it.">
      <form onSubmit={handleSignup} className="space-y-4">
        <Field id="signup-email" label="Email">
          <Input id="signup-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required
            autoComplete="email" placeholder="you@company.com" autoFocus />
        </Field>
        <Field id="signup-password" label="Password">
          <Input id="signup-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
            required maxLength={72} autoComplete="new-password" aria-describedby="signup-password-hint" />
        </Field>
        <div id="signup-password-hint"><PasswordHint password={password} email={email} /></div>
        <InlineError message={error} />
        <Button type="submit" size="lg" disabled={loading || !policyOk} className="h-11 w-full sm:h-10">
          {loading ? 'Sending…' : 'Send code'}
        </Button>
        <BackToLogin onClick={onBack} />
      </form>
    </StepShell>
  );
}
