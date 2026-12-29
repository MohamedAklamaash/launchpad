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

export function stashInviteToken(storage: Pick<Storage, 'setItem'>, token: string): void {
  storage.setItem(PENDING_INVITE_KEY, token);
}

export function readStashedInviteToken(storage: Pick<Storage, 'getItem'>): string | null {
  const value = storage.getItem(PENDING_INVITE_KEY);
  return value && TOKEN_RE.test(value) ? value : null;
}

export function clearInviteToken(storage: Pick<Storage, 'removeItem'>): void {
  storage.removeItem(PENDING_INVITE_KEY);
}

export function hasPendingInviteToken(storage: Pick<Storage, 'getItem'>): boolean {
  return readStashedInviteToken(storage) !== null;
}

export type AcceptFailure = 'invalid' | 'already-member' | 'unlinked' | 'retry';

export function classifyAcceptFailure(status: number | undefined, message: string | undefined): AcceptFailure {
  if (status === 400) return 'invalid';
  if (status === 409) return message && /already a member/i.test(message) ? 'already-member' : 'unlinked';
  return 'retry';
}
