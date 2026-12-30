import { GitBranch, Github, Gitlab, type LucideIcon } from 'lucide-react';

export interface SourceConnect {
  token_label: string;
  token_url: string;
  scopes: string[];
  supports_base_url: boolean;
  default_base_url: string | null;
  username_label: string | null;
  help: string;
}

export interface SourceOAuth {
  path: string;
}

export interface SourceProviderCap {
  id: string;
  label: string;
  connect: SourceConnect | null;
  oauth: SourceOAuth | null;
}

export const DEFAULT_SOURCE_PROVIDER = 'github';

const GITHUB_ONLY: SourceProviderCap[] = [
  { id: DEFAULT_SOURCE_PROVIDER, label: 'GitHub', connect: null, oauth: { path: '/api/user/github/link' } },
];

const ICONS: Record<string, LucideIcon> = { github: Github, gitlab: Gitlab };

const HOST_URL = /^https:\/\/[^/\s]+\/[^/\s]+\/[^/\s]+/i;
const URL_PATTERNS: Record<string, RegExp> = { github: /^https:\/\/github\.com\/[^/\s]+\/[^/\s]+/i };

export function sourceIcon(id: string): LucideIcon {
  return ICONS[id] ?? GitBranch;
}

export function isRepoUrl(id: string, url: string): boolean {
  return (URL_PATTERNS[id] ?? HOST_URL).test(url.trim());
}

export function repoUrlPlaceholder(id: string): string {
  return id === DEFAULT_SOURCE_PROVIDER ? 'https://github.com/owner/repo' : 'https://host/owner/repo';
}

export function shortRepoName(url: string): string {
  return url.replace(/^https:\/\/[^/]+\//i, '');
}

function isOAuth(value: unknown): value is SourceOAuth {
  const v = value as SourceOAuth | null;
  return !!v && typeof v === 'object' && typeof v.path === 'string' && v.path.startsWith('/api/');
}

function isConnect(value: unknown): value is SourceConnect {
  const v = value as SourceConnect | null;
  return !!v && typeof v === 'object' && typeof v.token_url === 'string' && Array.isArray(v.scopes);
}

/** Capabilities without a usable list (older server, flag off, load failed) mean GitHub only. */
export function normalizeSourceProviders(raw: unknown): SourceProviderCap[] {
  if (!Array.isArray(raw)) return GITHUB_ONLY;
  const list = raw
    .filter((p): p is Record<string, unknown> => !!p && typeof p === 'object' && typeof (p as { id?: unknown }).id === 'string')
    .map((p) => ({
      id: p.id as string,
      label: typeof p.label === 'string' && p.label ? p.label : (p.id as string),
      connect: isConnect(p.connect) ? p.connect : null,
      oauth: isOAuth(p.oauth) ? p.oauth : null,
    }));
  return list.length > 0 ? list : GITHUB_ONLY;
}

export function sourceLabel(providers: SourceProviderCap[], id: string): string {
  return providers.find((p) => p.id === id)?.label ?? id;
}

export interface ConnectDraft {
  token: string;
  baseUrl: string;
  username: string;
}

export function connectPayload(connect: SourceConnect, draft: ConnectDraft) {
  const base = draft.baseUrl.trim();
  const user = draft.username.trim();
  return {
    token: draft.token.trim(),
    ...(connect.supports_base_url && base ? { base_url: base } : {}),
    ...(connect.username_label && user ? { username: user } : {}),
  };
}

export function connectDraftError(connect: SourceConnect, draft: ConnectDraft): string | null {
  if (!draft.token.trim()) return `Paste the ${connect.token_label.toLowerCase()} first.`;
  const base = draft.baseUrl.trim();
  if (connect.supports_base_url && base && !/^https:\/\/[^/\s]+/i.test(base)) {
    return 'The server address must start with https://.';
  }
  return null;
}

export type ConnectKind = 'oauth' | 'token' | 'none';

export function connectKind(provider: SourceProviderCap): ConnectKind {
  if (provider.oauth) return 'oauth';
  return provider.connect ? 'token' : 'none';
}

const LINK_ERRORS: Record<string, string> = {
  access_denied: 'GitHub was not connected: you cancelled at GitHub.',
  oauth_state: 'Connecting took too long or was opened in another browser. Try again.',
  oauth_missing_code: 'Connecting did not finish. Try again.',
  oauth_failed: 'Connecting failed. Try again.',
  github_in_use: 'That GitHub account is already used by another Launchpad account.',
  github_other_account: 'This account is already connected to a different GitHub account. Disconnect it first.',
  oauth_in_use: 'That account is already used by another Launchpad account.',
  oauth_other_account: 'This account is already connected to a different account at that provider. Disconnect it first.',
  link_no_account: 'Sign in again, then connect GitHub.',
};

export function linkErrorMessage(code: string): string {
  return Object.hasOwn(LINK_ERRORS, code) ? LINK_ERRORS[code] : 'Connecting failed. Try again.';
}

export const RECONNECT_CODES = new Set([
  'source_not_connected',
  'source_token_invalid',
  'github_not_connected',
  'github_token_invalid',
]);
