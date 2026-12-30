'use client';

import { lazy, Suspense, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuthStore } from '@/lib/store/auth';
import { authApi } from '@/lib/api/auth';
import { readCardShape, readLastUsed, rememberCardShape, rememberLastUsed, type SignInMethods } from '@/lib/sign-in-methods';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { postLoginPath, rememberNext, safeNextPath } from '@/lib/post-login';
import { credentialsErrorMessage, existingAccountMessage, loginErrorMessage, type ExistingAccountNotice } from '@/lib/login-error';
import { ACCEPT_PATH } from '@/lib/invite-token';
import { toast } from 'sonner';
import { describeApiError } from '@/lib/api-error';
import { PasswordHint } from '@/components/auth/password-hint';
import { checkPassword } from '@/lib/password-policy';
import { BackToLogin } from './_components/back-to-login';
import { Field } from './_components/field';
import { AuthShell } from './_components/auth-shell';
import { StepShell } from './_components/step-shell';
import { SignInCard } from './_components/sign-in-card';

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
  const [shape, setShape] = useState({ providers: 1, emailSignup: false });
  const [lastUsed, setLastUsed] = useState<string | null>(null);
  const [pendingProvider, setPendingProvider] = useState<string | null>(null);

  useEffect(() => {
    setShape(readCardShape());
    setLastUsed(readLastUsed());
    const reset = () => setPendingProvider(null);
    window.addEventListener('pageshow', reset);
    authApi.methods().then((m) => {
      setMethods(m);
      rememberCardShape(m);
    }).catch(() => setMethods({ methods: [{ id: 'github', label: 'GitHub' }], emailSignup: false }));
    return () => window.removeEventListener('pageshow', reset);
  }, []);

  const startProvider = (id: string) => {
    if (ORGS_ENABLED) rememberNext(nextParam);
    rememberLastUsed(id);
    setPendingProvider(id);
    authApi.signIn(id, methods?.methods.find((m) => m.id === id)?.loginPath);
  };

  const notice: ExistingAccountNotice | null = useMemo(
    () => existingAccountMessage(searchParams?.get('error') ?? null, searchParams?.get('method') ?? null, methods?.methods ?? []),
    [searchParams, methods],
  );

  useEffect(() => {
    if (resendIn <= 0) return;
    const timer = setTimeout(() => setResendIn((n) => n - 1), 1000);
    return () => clearTimeout(timer);
  }, [resendIn]);

  useEffect(() => {
    if (!searchParams) return;
    if (isAuthenticated) router.push(ORGS_ENABLED ? postLoginPath(safeNextPath(searchParams.get('next'))) : '/dashboard');
    const error = searchParams.get('error') === 'account_exists' ? null : loginErrorMessage(searchParams.get('error'));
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
      rememberLastUsed('email');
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
      <SignInCard
        title={invitationWaiting ? 'Sign in to accept your invitation' : 'Sign in to Launchpad'}
        description={
          invitationWaiting
            ? 'You have been invited to an organization. Sign in with the account the invitation was sent to, and you join it straight away.'
            : 'Use a connected account, or the email and password on your account.'
        }
        methods={methods}
        shape={shape}
        lastUsed={lastUsed}
        pending={pendingProvider}
        notice={notice}
        email={email}
        password={password}
        loading={loading}
        resetRequired={resetRequired}
        onEmail={setEmail}
        onPassword={setPassword}
        onProvider={startProvider}
        onSubmit={handleLogin}
        onForgot={() => setStep('forgot')}
        onSignup={() => setStep('signup')}
      />
    );
  };

  return <AuthShell panel={false} card>{renderStep()}</AuthShell>;
}
