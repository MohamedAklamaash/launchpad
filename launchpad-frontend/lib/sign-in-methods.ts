import { Github, Gitlab, type LucideIcon } from 'lucide-react';

export interface SignInMethodEntry {
  id: string;
  label: string;
  login_path: string;
}

export interface SignInMethods {
  github: boolean;
  google: boolean;
  email_signup: boolean;
  methods: SignInMethodEntry[];
}

const ICONS: Record<string, LucideIcon> = { github: Github, gitlab: Gitlab };

export function signInIcon(id: string): LucideIcon | null {
  return ICONS[id] ?? null;
}

const GITHUB_ENTRY: SignInMethodEntry = { id: 'github', label: 'GitHub', login_path: '/api/user/login' };
const GOOGLE_ENTRY: SignInMethodEntry = { id: 'google', label: 'Google', login_path: '/api/user/google/login' };

function isEntry(value: unknown): value is SignInMethodEntry {
  const v = value as SignInMethodEntry | null;
  return (
    !!v &&
    typeof v === 'object' &&
    typeof v.id === 'string' &&
    typeof v.label === 'string' &&
    v.label !== '' &&
    typeof v.login_path === 'string' &&
    v.login_path.startsWith('/api/')
  );
}

/** An older server sends only the booleans; derive the list from them so GitHub and Google keep working. */
export function normalizeSignInMethods(data: unknown): SignInMethods {
  const raw = (data ?? {}) as Partial<Record<keyof SignInMethods, unknown>>;
  const google = raw.google === true;
  const listed = Array.isArray(raw.methods) ? raw.methods.filter(isEntry) : [];
  const methods = listed.length > 0 ? listed : google ? [GITHUB_ENTRY, GOOGLE_ENTRY] : [GITHUB_ENTRY];
  return { github: true, google, email_signup: raw.email_signup === true, methods };
}
