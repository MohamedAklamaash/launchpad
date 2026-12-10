'use client';

import { Suspense, useEffect, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { AuthShell, AuthSpinner } from '@/app/login/_components/auth-shell';
import { useAuthStore } from '@/lib/store/auth';
import { authApi } from '@/lib/api/auth';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { postLoginPath } from '@/lib/post-login';

function AuthCallbackInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const setAuth = useAuthStore((state) => state.setAuth);
  const handledRef = useRef(false);

  useEffect(() => {
    if (handledRef.current) return;
    handledRef.current = true;

    const handleCallback = async () => {
      const error = searchParams.get('error');

      if (error) {
        router.push(`/login?error=${encodeURIComponent(error)}`);
        return;
      }

      const hashParams = new URLSearchParams(window.location.hash.slice(1));
      const accessToken = hashParams.get('access_token');
      const refreshToken = hashParams.get('refresh_token');
      window.history.replaceState(null, '', window.location.pathname);

      if (accessToken && refreshToken) {
        try {
          localStorage.setItem('access_token', accessToken);
          localStorage.setItem('refresh_token', refreshToken);

          const user = await authApi.getCurrentUser();
          setAuth(user, accessToken, refreshToken);

          router.push(ORGS_ENABLED ? postLoginPath() : '/dashboard');
        } catch (err) {
          console.error('Auth callback error:', err);
          router.push('/login?error=Authentication failed');
        }
      } else {
        router.push('/login?error=Missing tokens');
      }
    };

    handleCallback();
  }, [searchParams, router, setAuth]);

  return (
    <AuthShell>
      <div role="status" className="space-y-4">
        <AuthSpinner />
        <div className="space-y-1.5">
          <h1 className="text-2xl font-semibold text-foreground">Signing you in</h1>
          <p className="text-sm text-muted-foreground">This takes a moment.</p>
        </div>
      </div>
    </AuthShell>
  );
}

export default function AuthCallback() {
  return (
    <Suspense>
      <AuthCallbackInner />
    </Suspense>
  );
}
