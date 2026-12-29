'use client';

import { Suspense, useEffect, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { AuthShell, AuthSpinner } from '@/app/login/_components/auth-shell';
import { useAuthStore } from '@/lib/store/auth';
import { authApi } from '@/lib/api/auth';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { postLoginPath } from '@/lib/post-login';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { toast } from 'sonner';
import { describeApiError } from '@/lib/api-error';

function AuthenticateWithOtpInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const setAuth = useAuthStore((s) => s.setAuth);
  const ran = useRef(false);
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const email = searchParams.get('email');
  const otp = searchParams.get('otp');

  const submit = (newPassword?: string) => {
    if (!email || !otp) return;
    setSubmitting(true);
    authApi.verifyOtp(email, otp, newPassword)
      .then((res) => {
        setAuth(res.user, res.access_token, res.refresh_token);
        toast.success('You\'re signed in.');
        router.replace(ORGS_ENABLED ? postLoginPath() : '/dashboard');
      })
      .catch((err) => {
        const info = describeApiError(err, 'This link is invalid or has expired.');
        const passwordProblem = (info.status === 400 && !/invalid or expired/i.test(info.message)) || info.status === 422;
        if (passwordProblem) {
          toast.error(info.message);
          setSubmitting(false);
          return;
        }
        toast.error(
          /invalid or expired/i.test(info.message)
            ? 'This sign-in link is invalid or has expired. Sign in with your email to get a new code.'
            : info.message,
        );
        router.replace(`/login?email=${encodeURIComponent(email)}`);
      });
  };

  useEffect(() => {
    if (ran.current) return;
    ran.current = true;

    if (!email || !otp) {
      toast.error('This sign-in link is not valid.');
      router.replace('/login');
      return;
    }

    if (!ORGS_ENABLED) submit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <AuthShell>
      {ORGS_ENABLED && email && otp && !submitting ? (
        <form
          onSubmit={(e) => { e.preventDefault(); submit(password || undefined); }}
          className="space-y-6"
        >
          <div className="space-y-2">
            <h1 className="text-2xl font-semibold text-foreground">Confirm your email</h1>
            <p className="text-sm text-muted-foreground">
              Choose a password for <span className="font-mono text-foreground">{email}</span>, or leave it blank to continue without one.
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="new-password">Password (optional)</Label>
            <Input id="new-password" type="password" value={password} minLength={10} maxLength={72}
              autoComplete="new-password"
              onChange={(e) => setPassword(e.target.value)} />
            <p className="text-xs text-muted-foreground">10 to 72 characters.</p>
          </div>
          <Button type="submit" size="lg" className="w-full">Continue</Button>
        </form>
      ) : (
        <div role="status" className="space-y-4">
          <AuthSpinner />
          <div className="space-y-1.5">
            <h1 className="text-2xl font-semibold text-foreground">Checking your link</h1>
            <p className="text-sm text-muted-foreground">This takes a moment.</p>
          </div>
        </div>
      )}
    </AuthShell>
  );
}

export default function AuthenticateWithOtpPage() {
  return (
    <Suspense>
      <AuthenticateWithOtpInner />
    </Suspense>
  );
}
