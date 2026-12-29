export type TokenScope = 'read' | 'deploy';

export interface ApiToken {
  id: string;
  name: string;
  scope: TokenScope;
  org_id: string;
  org_name: string | null;
  token_prefix: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  last_used_ip: string | null;
  revoked_at: string | null;
}

export interface CreatedApiToken {
  id: string;
  name: string;
  scope: TokenScope;
  org_id: string;
  expires_at: string;
  token: string;
}

export interface CreateApiTokenInput {
  name: string;
  scope: TokenScope;
  org_id?: string;
  expires_in_days: number;
}

export const EXPIRY_CHOICES = [
  { days: 30, label: '30 days' },
  { days: 90, label: '90 days' },
  { days: 180, label: '180 days' },
  { days: 365, label: '365 days' },
] as const;

export const DEFAULT_EXPIRY_DAYS = 90;
export const NAME_MAX = 64;

export const SCOPE_LABEL: Record<TokenScope, string> = { read: 'Read', deploy: 'Deploy' };

export type TokenStatus = 'active' | 'expired' | 'revoked';

export const STATUS_LABEL: Record<TokenStatus, string> = {
  active: 'Active',
  expired: 'Expired',
  revoked: 'Revoked',
};

export function tokenStatus(t: Pick<ApiToken, 'expires_at' | 'revoked_at'>, now: number = Date.now()): TokenStatus {
  if (t.revoked_at) return 'revoked';
  return new Date(t.expires_at).getTime() <= now ? 'expired' : 'active';
}

export const loginSnippet = (token: string) => `launchpad login --token ${token}`;
export const envSnippet = (token: string) => `export LAUNCHPAD_TOKEN=${token}`;

export function nameError(name: string): string | null {
  const n = name.trim();
  if (!n) return 'Give the token a name so you can recognise it later.';
  if (n.length > NAME_MAX) return `Use at most ${NAME_MAX} characters.`;
  return null;
}
