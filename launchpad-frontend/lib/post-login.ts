import { ACCEPT_PATH, hasPendingInviteToken } from '@/lib/invite-token';

const NEXT_KEY = 'launchpad.post_login_next';

const SAFE_NEXT_RE = /^\/(?!\/)[A-Za-z0-9/_-]*$/;

export function safeNextPath(value: string | null | undefined): string | null {
  return value && SAFE_NEXT_RE.test(value) ? value : null;
}

export function rememberNext(next: string | null): void {
  try {
    if (next) sessionStorage.setItem(NEXT_KEY, next);
  } catch {
  }
}

export function postLoginPath(explicitNext?: string | null): string {
  try {
    if (hasPendingInviteToken(sessionStorage)) return ACCEPT_PATH;
    const stored = safeNextPath(sessionStorage.getItem(NEXT_KEY));
    sessionStorage.removeItem(NEXT_KEY);
    return safeNextPath(explicitNext) ?? stored ?? '/dashboard';
  } catch {
    return safeNextPath(explicitNext) ?? '/dashboard';
  }
}

export function loginUrlWithNext(path: string): string {
  const next = safeNextPath(path);
  return next ? `/login?next=${encodeURIComponent(next)}` : '/login';
}
