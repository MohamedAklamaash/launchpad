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

export interface SourceProviderCap {
  id: string;
  label: string;
  connect: SourceConnect | null;
}

export const DEFAULT_SOURCE_PROVIDER = 'github';

const GITHUB_ONLY: SourceProviderCap[] = [{ id: DEFAULT_SOURCE_PROVIDER, label: 'GitHub', connect: null }];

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
