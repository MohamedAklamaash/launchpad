'use client';

import { lazy, Suspense, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Github } from 'lucide-react';
import { useAuthStore } from '@/lib/store/auth';
import { authApi, type SignInMethods } from '@/lib/api/auth';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { postLoginPath, rememberNext, safeNextPath } from '@/lib/post-login';
import { credentialsErrorMessage, loginErrorMessage } from '@/lib/login-error';
import { ACCEPT_PATH } from '@/lib/invite-token';
import { toast } from 'sonner';
import { describeApiError } from '@/lib/api-error';
import { PasswordHint } from '@/components/auth/password-hint';
import { checkPassword } from '@/lib/password-policy';
import { BackToLogin } from './_components/back-to-login';
import { Field } from './_components/field';
import { AuthShell } from './_components/auth-shell';
import { StepShell } from './_components/step-shell';

const RESEND_SECONDS = 60;

const SignupSteps = lazy(() => import('./_components/signup-steps'));

type CredsStep = 'login' | 'signup' | 'otp' | 'forgot' | 'verify-reset' | 'reset-done';

// Not useSearchParams: that hook makes the statically rendered page bail out to client rendering,
// so the sign-in form would only appear once the JS bundle has run. null while prerendering.
const noSubscribe = () => () => {};
function useQuery() {
  const search = useSyncExternalStore(noSubscribe, () => window.location.search, () => null);
  return useMemo(() => (search === null ? null : new URLSearchParams(search)), [search]);
}

export default function LoginPage() {
  const router = useRouter();
  const searchParams = useQuery();
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const setAuth = useAuthStore((s) => s.setAuth);

  const nextParam = ORGS_ENABLED ? safeNextPath(searchParams?.get('next') ?? null) : null;
  const invitationWaiting = nextParam === ACCEPT_PATH;
  const afterLogin = () => (ORGS_ENABLED ? postLoginPath(nextParam) : '/dashboard');

  const [step, setStep] = useState<CredsStep>('login');
  const [typedEmail, setEmail] = useState<string | null>(null);
  const email = typedEmail ?? searchParams?.get('email') ?? '';
  const [password, setPassword] = useState('');
  const [otp, setOtp] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [otpPassword, setOtpPassword] = useState('');
  const [resetRequired, setResetRequired] = useState(false);
  const [resendIn, setResendIn] = useState(0);
  const [loading, setLoading] = useState(false);
  const [methods, setMethods] = useState<SignInMethods | null>(null);

  useEffect(() => {
    authApi.methods().then(setMethods).catch(() => setMethods(null));
  }, []);

  useEffect(() => {
    if (resendIn <= 0) return;
    const timer = setTimeout(() => setResendIn((n) => n - 1), 1000);
    return () => clearTimeout(timer);
  }, [resendIn]);

  useEffect(() => {
    if (!searchParams) return;
    if (isAuthenticated) router.push(ORGS_ENABLED ? postLoginPath(safeNextPath(searchParams.get('next'))) : '/dashboard');
    const error = loginErrorMessage(searchParams.get('error'));
    if (error) toast.error(error, { id: 'login-error' });
    if (ORGS_ENABLED && searchParams.get('reason') === 'reauth') {
      toast.info('Sign in again to confirm this change.', { id: 'reauth-notice' });
    }
  }, [isAuthenticated, router, searchParams]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      setResetRequired(false);
      const res = await authApi.credentialsLogin(email, password);
      setAuth(res.user, res.access_token, res.refresh_token);
      router.push(afterLogin());
    } catch (err: unknown) {
      const info = describeApiError(err, 'Sign-in failed. Check your connection and try again.');
      const msg = info.message;
      if (msg.toLowerCase().includes('otp pending')) {
        toast.info('Enter the code we emailed you to finish signing in.');
        setStep('otp');
      } else if (msg.toLowerCase().includes('password reset required')) {
        setResetRequired(true);
      } else if (info.status === 401 || info.status === 400) {
        toast.error(`${credentialsErrorMessage(msg)} Check both fields, or use Forgot your password below.`);
      } else {
        toast.error(msg);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      const res = await authApi.verifyOtp(email, otp, otpPassword || undefined);
      setAuth(res.user, res.access_token, res.refresh_token);
      router.push(afterLogin());
    } catch (err: unknown) {
      const info = describeApiError(err, 'That code is wrong or has expired.');
      toast.error(
        info.status === 429
          ? 'Too many wrong codes. Sign in again to get a new code.'
          : /invalid or expired/i.test(info.message)
            ? 'That code is wrong or has expired. Check the latest email, or sign in again for a new code.'
            : info.message,
      );
    } finally {
      setLoading(false);
    }
  };

  const requestCode = async (): Promise<boolean> => {
    setLoading(true);
    try {
      await authApi.forgotPassword(email);
      setResendIn(RESEND_SECONDS);
      return true;
    } catch (err: unknown) {
      const info = describeApiError(err, 'Could not send the code. Try again.');
      toast.error(
        info.status === 422
          ? 'Enter a valid email address, like you@company.com.'
          : info.message,
      );
      return false;
    } finally {
      setLoading(false);
    }
  };

  const handleForgotPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await requestCode()) {
      setOtp('');
      setStep('verify-reset');
    }
  };

  const handleResend = async () => {
    if (resendIn > 0 || loading) return;
    if (await requestCode()) toast.info('Requested another code. It can take a minute to arrive.');
  };

  const handleVerifyResetOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      const { token } = await authApi.verifyResetOtp(email, otp);
      setResetToken(token);
      setOtp('');
      setStep('reset-done');
    } catch (err: unknown) {
      const info = describeApiError(err, 'That code is wrong or has expired.');
      if (info.status === 429 && /request a new code/i.test(info.message)) {
        setOtp('');
        toast.error('Too many wrong codes. Request a new code.');
      } else if (info.status === 400) {
        toast.error('That code is wrong or has expired. Check the latest email, or request a new code below.');
      } else {
        toast.error(info.message);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      await authApi.resetPassword(resetToken, newPassword);
      toast.success('Password updated. Sign in with the new one.');
      setStep('login');
      setNewPassword('');
      setResetToken('');
      setPassword('');
    } catch (err: unknown) {
      const info = describeApiError(err, 'Could not update the password. Try again.');
      if (info.status === 401) {
        toast.error('This reset session expired or was already used. Request a new code.');
        setResetToken('');
        setStep('forgot');
      } else {
        toast.error(info.message);
      }
    } finally {
      setLoading(false);
    }
  };

  const renderStep = () => {
    if (step === 'signup') return (
      <Suspense fallback={<p role="status" className="text-sm text-muted-foreground">Loading…</p>}>
        <SignupSteps initialEmail={email} afterLogin={afterLogin} onNavigate={router.push} onBack={() => setStep('login')} />
      </Suspense>
    );

    if (step === 'otp') return (
      <StepShell title="Check your email" description={<>We sent a 6-digit code to <span className="font-mono text-foreground">{email}</span>.</>}>
        <form onSubmit={handleVerifyOtp} className="space-y-4">
          <Field id="otp" label="Code">
            <Input id="otp" value={otp} onChange={(e) => setOtp(e.target.value)} required maxLength={6}
              inputMode="numeric" autoComplete="one-time-code" placeholder="000000"
              className="h-10 text-center font-mono text-lg tracking-[0.4em]" />
          </Field>
          {ORGS_ENABLED && (
            <Field id="otp-password" label="Password (optional)" hint="10 to 72 characters. Set one now to sign in with email next time.">
              <Input id="otp-password" type="password" value={otpPassword}
                onChange={(e) => setOtpPassword(e.target.value)} maxLength={72}
                autoComplete="new-password" />
            </Field>
          )}
          {ORGS_ENABLED && otpPassword && (
            <PasswordHint password={otpPassword} email={email} />
          )}
          <Button type="submit" size="lg" disabled={loading || (!!otpPassword && !checkPassword(otpPassword, { email }).every((c) => c.ok))} className="w-full">
            {loading ? 'Verifying…' : 'Verify and sign in'}
          </Button>
          <BackToLogin onClick={() => { setStep('login'); setOtp(''); }} />
        </form>
      </StepShell>
    );

    if (step === 'forgot') return (
      <StepShell title="Reset your password" description="Enter your email and we'll send a 6-digit code.">
        <form onSubmit={handleForgotPassword} className="space-y-4">
          <Field id="email" label="Email">
            <Input id="email" type="email" value={email} autoComplete="email"
              onChange={(e) => setEmail(e.target.value)} required />
          </Field>
          <Button type="submit" size="lg" disabled={loading} className="w-full">
            {loading ? 'Sending…' : 'Send code'}
          </Button>
          <BackToLogin onClick={() => setStep('login')} />
        </form>
      </StepShell>
    );

    if (step === 'verify-reset') return (
      <StepShell title="Enter the code" description={<>If an account exists for <span className="font-mono text-foreground">{email}</span>, a code is on its way. It can take a minute. You can ask for another code in 60 seconds.</>}>
        <form onSubmit={handleVerifyResetOtp} className="space-y-4">
          <Field id="reset-otp" label="Code">
            <Input id="reset-otp" value={otp} onChange={(e) => setOtp(e.target.value)} required maxLength={6}
              inputMode="numeric" autoComplete="one-time-code" placeholder="000000"
              className="h-10 text-center font-mono text-lg tracking-[0.4em]" />
          </Field>
          <Button type="submit" size="lg" disabled={loading} className="w-full">
            {loading ? 'Verifying…' : 'Continue'}
          </Button>
          <button type="button" onClick={handleResend} disabled={resendIn > 0 || loading}
            className="w-full rounded-md py-1 text-xs text-muted-foreground transition-colors enabled:hover:text-foreground disabled:opacity-70">
            {resendIn > 0 ? `Send another code in ${resendIn}s` : 'Send another code'}
          </button>
          <BackToLogin onClick={() => { setStep('login'); setOtp(''); }} />
        </form>
      </StepShell>
    );

    if (step === 'reset-done') return (
      <StepShell title="Choose a new password">
        <form onSubmit={handleResetPassword} className="space-y-4">
          <Field id="new-password" label="New password">
            <Input id="new-password" type="password" value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)} required
              autoComplete="new-password" />
          </Field>
          <PasswordHint password={newPassword} email={email} />
          <Button type="submit" size="lg" disabled={loading || !checkPassword(newPassword, { email }).every((c) => c.ok)} className="w-full">
            {loading ? 'Saving…' : 'Update password'}
          </Button>
        </form>
      </StepShell>
    );

    return (
      <StepShell
        title={invitationWaiting ? 'Sign in to accept your invitation' : 'Sign in to Launchpad'}
        description={
          invitationWaiting
            ? 'You have been invited to an organization. Sign in with the account the invitation was sent to, and you join it straight away.'
            : 'Use GitHub, or the email and password on your account.'
        }
      >
        <div className="space-y-5">
          <Button
            type="button"
            variant="outline"
            size="lg"
            className="w-full gap-2"
            onClick={() => { if (ORGS_ENABLED) rememberNext(nextParam); authApi.githubLogin(); }}
          >
            <Github className="size-4" />
            Continue with GitHub
          </Button>
          {methods?.google && (
            <Button
              type="button"
              variant="outline"
              size="lg"
              className="w-full"
              onClick={() => { if (ORGS_ENABLED) rememberNext(nextParam); authApi.googleLogin(); }}
            >
              Continue with Google
            </Button>
          )}

          <div className="flex items-center gap-3 text-xs text-muted-foreground" role="separator" aria-label="or">
            <span className="h-px flex-1 bg-border" />
            or
            <span className="h-px flex-1 bg-border" />
          </div>

          <form onSubmit={handleLogin} className="space-y-4">
            <Field id="email" label="Email">
              <Input id="email" type="email" value={email} autoComplete="email" placeholder="you@company.com"
                onChange={(e) => setEmail(e.target.value)} required />
            </Field>
            <Field id="password" label="Password">
              <Input id="password" type="password" value={password} autoComplete="current-password"
                onChange={(e) => setPassword(e.target.value)} required />
            </Field>
            {resetRequired && (
              <div role="alert" className="rounded-md border border-warning/30 bg-warning-soft px-3 py-2.5 text-xs text-foreground">
                <p>Your password needs resetting. The old one no longer works.</p>
                <button type="button" onClick={() => setStep('forgot')}
                  className="mt-1 font-medium text-brand underline-offset-2 hover:underline">
                  Reset it with a code by email
                </button>
              </div>
            )}
            <Button type="submit" size="lg" disabled={loading} className="w-full">
              {loading ? 'Signing in…' : 'Sign in'}
            </Button>
            <button type="button" onClick={() => setStep('forgot')}
              className="w-full rounded-md py-1 text-xs text-muted-foreground transition-colors hover:text-foreground">
              Forgot your password?
            </button>
            {methods?.email_signup && (
              <Button type="button" variant="ghost" size="lg" className="w-full" onClick={() => setStep('signup')}>
                Create an account
              </Button>
            )}
          </form>
        </div>
      </StepShell>
    );
  };

  return <AuthShell>{renderStep()}</AuthShell>;
}
