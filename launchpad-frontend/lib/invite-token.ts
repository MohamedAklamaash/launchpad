export const PENDING_INVITE_KEY = 'launchpad.pending_invite_token';
export const ACCEPT_PATH = '/invitations/accept';

const TOKEN_RE = /^[A-Za-z0-9_-]{43}$/;

export function tokenFromHash(hash: string): string | null {
  const value = new URLSearchParams(hash.replace(/^#/, '')).get('token');
  return value && TOKEN_RE.test(value) ? value : null;
}

interface FragmentWindow {
  location: { hash: string; pathname: string };
  history: { replaceState: (data: unknown, unused: string, url: string) => void };
}

export function takeTokenFromUrl(win: FragmentWindow): string | null {
  const token = tokenFromHash(win.location.hash);
  win.history.replaceState(null, '', win.location.pathname);
  return token;
}

export const INVITE_TOKEN_TTL_MS = 30 * 60 * 1000;

export function stashInviteToken(storage: Pick<Storage, 'setItem'>, token: string, now: number = Date.now()): void {
  storage.setItem(PENDING_INVITE_KEY, JSON.stringify({ token, expiresAt: now + INVITE_TOKEN_TTL_MS }));
}

export function readStashedInviteToken(
  storage: Pick<Storage, 'getItem' | 'removeItem'>,
  now: number = Date.now(),
): string | null {
  const raw = storage.getItem(PENDING_INVITE_KEY);
  if (!raw) return null;
  const entry = parseStash(raw);
  if (entry && entry.expiresAt > now) return entry.token;
  storage.removeItem(PENDING_INVITE_KEY);
  return null;
}

function parseStash(raw: string): { token: string; expiresAt: number } | null {
  try {
    const value = JSON.parse(raw) as { token?: unknown; expiresAt?: unknown };
    if (typeof value.token !== 'string' || !TOKEN_RE.test(value.token)) return null;
    if (typeof value.expiresAt !== 'number') return null;
    return { token: value.token, expiresAt: value.expiresAt };
  } catch {
    return null;
  }
}

export function clearInviteToken(storage: Pick<Storage, 'removeItem'>): void {
  storage.removeItem(PENDING_INVITE_KEY);
}

export function hasPendingInviteToken(storage: Pick<Storage, 'getItem' | 'removeItem'>, now?: number): boolean {
  return readStashedInviteToken(storage, now) !== null;
}

export type AcceptFailure = 'invalid' | 'email-mismatch' | 'already-member' | 'unlinked' | 'retry';

export interface EmailMismatch {
  invitedEmailHint: string;
  signedInEmailHidden: boolean;
}

export function emailMismatchFrom(data: unknown): EmailMismatch | null {
  const details = (data as { details?: { code?: unknown; invited_email_hint?: unknown; signed_in_email_hidden?: unknown } } | null)?.details;
  if (details?.code !== 'invitation_email_mismatch' || typeof details.invited_email_hint !== 'string') return null;
  return { invitedEmailHint: details.invited_email_hint, signedInEmailHidden: details.signed_in_email_hidden === true };
}

export function classifyAcceptFailure(status: number | undefined, message: string | undefined, data?: unknown): AcceptFailure {
  if (status === 400) return emailMismatchFrom(data) ? 'email-mismatch' : 'invalid';
  if (status === 409) return message && /already a member/i.test(message) ? 'already-member' : 'unlinked';
  return 'retry';
}
