export interface SignInMethod {
  id: string;
  label: string;
  /** Where the server says sign-in starts (an /api path); absent on older servers. */
  loginPath?: string;
}

export interface SignInMethods {
  /** Provider buttons, in the order the server gave them (GitHub first on today's shape). */
  methods: SignInMethod[];
  emailSignup: boolean;
}

const KNOWN_LABELS: Record<string, string> = { github: 'GitHub', google: 'Google', gitlab: 'GitLab', bitbucket: 'Bitbucket' };
const NOT_A_PROVIDER = new Set(['email', 'email_signup', 'password']);
const ID = /^[a-z][a-z0-9_-]{0,31}$/;

function labelFor(id: string, given: unknown): string {
  if (typeof given === 'string' && given.trim()) return given.trim();
  return KNOWN_LABELS[id] ?? id.charAt(0).toUpperCase() + id.slice(1);
}

function fromEntry(entry: unknown): SignInMethod | null {
  if (typeof entry === 'string') return ID.test(entry) && !NOT_A_PROVIDER.has(entry) ? { id: entry, label: labelFor(entry, null) } : null;
  const e = entry as { id?: unknown; label?: unknown; enabled?: unknown; login_path?: unknown } | null;
  if (!e || typeof e.id !== 'string' || !ID.test(e.id) || NOT_A_PROVIDER.has(e.id) || e.enabled === false) return null;
  const loginPath = typeof e.login_path === 'string' && /^\/api\/[A-Za-z0-9/_-]+$/.test(e.login_path) ? e.login_path : undefined;
  return { id: e.id, label: labelFor(e.id, e.label), ...(loginPath ? { loginPath } : {}) };
}

/**
 * Reads `GET /api/auth/methods`. Two shapes are in the wild: the original `{github, google, email_signup}`
 * booleans, and a list of `{id, label}` entries (bare array, or under `methods`/`providers`). Both give the
 * same result; a provider the page has never heard of still gets a button, labelled by the server.
 * GitHub is always offered because sign-in with it is always on.
 */
export function normalizeSignInMethods(raw: unknown): SignInMethods {
  const data = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
  const listed = Array.isArray(raw) ? raw : (data.methods ?? data.providers);
  const found: SignInMethod[] = [];
  const add = (m: SignInMethod | null) => {
    if (m && !found.some((f) => f.id === m.id)) found.push(m);
  };
  if (Array.isArray(listed)) listed.forEach((entry) => add(fromEntry(entry)));
  if (!Array.isArray(raw)) {
    for (const [key, value] of Object.entries(data)) if (value === true) add(fromEntry(key));
  }
  const github = found.find((m) => m.id === 'github') ?? { id: 'github', label: 'GitHub' };
  const emailSignup =
    data.email_signup === true ||
    (Array.isArray(listed) && listed.some((e) => e === 'email_signup' || (e as { id?: unknown } | null)?.id === 'email_signup'));
  return { methods: [github, ...found.filter((m) => m.id !== 'github')], emailSignup };
}

/** Where a provider's sign-in starts on the gateway. Google predates the list and has its own path. */
export function signInPath(id: string, loginPath?: string): string {
  if (loginPath) return loginPath;
  return id === 'github' ? '/api/user/login' : `/api/user/${id}/login`;
}

const LAST_USED_KEY = 'launchpad.last-sign-in';

/** The method the person used last on this browser: a provider id or `email`. Never throws. */
export function readLastUsed(): string | null {
  try {
    const value = window.localStorage.getItem(LAST_USED_KEY);
    return value && /^[a-z][a-z0-9_-]{0,31}$/.test(value) ? value : null;
  } catch {
    return null;
  }
}

export function rememberLastUsed(id: string): void {
  try {
    window.localStorage.setItem(LAST_USED_KEY, id);
  } catch {
    // Private windows and blocked storage: the chip is a convenience.
  }
}

const SHAPE_KEY = 'launchpad.sign-in-shape';

/**
 * How many provider buttons and whether sign-up showed last time, so the skeleton on the next visit
 * is the height of the real card. First visit: one button, no sign-up row.
 */
export function readCardShape(): { providers: number; emailSignup: boolean } {
  try {
    const raw = JSON.parse(window.localStorage.getItem(SHAPE_KEY) ?? 'null') as { providers?: unknown; emailSignup?: unknown } | null;
    const providers = typeof raw?.providers === 'number' ? Math.min(Math.max(Math.trunc(raw.providers), 1), 4) : 1;
    return { providers, emailSignup: raw?.emailSignup === true };
  } catch {
    return { providers: 1, emailSignup: false };
  }
}

export function rememberCardShape(methods: SignInMethods): void {
  try {
    window.localStorage.setItem(SHAPE_KEY, JSON.stringify({ providers: methods.methods.length, emailSignup: methods.emailSignup }));
  } catch {
    // Same as the last-used chip: a convenience only.
  }
}

/**
 * The sign-up display name, derived from the address because the form asks for an email and a
 * password only. The server needs at least 3 characters; it can be renamed after sign-in.
 */
export function nameFromEmail(email: string): string {
  const local = email.trim().split('@')[0] ?? '';
  const words = local.replace(/[._+-]+/g, ' ').replace(/[^\p{L}\p{N} ]/gu, '').trim();
  return words.length >= 3 ? words.slice(0, 80) : 'Launchpad user';
}
