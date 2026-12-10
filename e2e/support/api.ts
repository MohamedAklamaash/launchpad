import { env, type TokenPair } from './env.ts';

export class ApiError extends Error {
  status: number;
  constructor(status: number, path: string, body: string) {
    super(`${status} on ${path}: ${body.slice(0, 300)}`);
    this.status = status;
  }
}

export async function api<T>(path: string, opts: { token?: string; method?: string; body?: unknown } = {}): Promise<T> {
  const res = await fetch(`${env.apiURL()}/api${path}`, {
    method: opts.method ?? (opts.body === undefined ? 'GET' : 'POST'),
    headers: {
      'Content-Type': 'application/json',
      ...(opts.token ? { Authorization: `Bearer ${opts.token}` } : {}),
    },
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
  const text = await res.text();
  if (!res.ok) throw new ApiError(res.status, path, text);
  return (text ? JSON.parse(text) : undefined) as T;
}

export function listOf<T>(payload: unknown): T[] {
  if (Array.isArray(payload)) return payload as T[];
  if (payload && typeof payload === 'object') {
    for (const key of ['results', 'items', 'data', 'organizations']) {
      const v = (payload as Record<string, unknown>)[key];
      if (Array.isArray(v)) return v as T[];
    }
  }
  return [];
}

function claims(token: string): { org_id?: string } {
  const part = token.split('.')[1] ?? '';
  return JSON.parse(Buffer.from(part, 'base64url').toString('utf8')) as { org_id?: string };
}

export async function intoOrg(pair: TokenPair, orgName: string): Promise<TokenPair> {
  const orgs = listOf<{ id?: string; organization_id?: string; name: string }>(
    await api('/organizations', { token: pair.access_token }),
  );
  const org = orgs.find((o) => o.name === orgName);
  if (!org) throw new Error(`Organization "${orgName}" not found for this user; seed the stack or set E2E_ORG_NAME`);
  const orgId = org.id ?? org.organization_id;
  if (claims(pair.access_token).org_id === orgId) return pair;
  const r = await api<Record<string, string>>('/auth/switch-org', {
    token: pair.access_token,
    body: { organization_id: orgId, refresh_token: pair.refresh_token },
  });
  const access_token = r.access_token ?? r.accessToken;
  const refresh_token = r.refresh_token ?? r.refreshToken;
  if (!access_token || !refresh_token) throw new Error('switch-org returned no tokens');
  return { access_token, refresh_token };
}
