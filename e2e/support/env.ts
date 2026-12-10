import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

export const STATE_DIR = resolve(import.meta.dirname, '..', '.state');
export const sessionFile = (i: number) => resolve(STATE_DIR, `session-${i}.json`);
export const SESSION_COUNT_FILE = resolve(STATE_DIR, 'session-count.json');
export const CAPABILITIES_FILE = resolve(STATE_DIR, 'capabilities.json');
export const memberFile = (role: string) => resolve(STATE_DIR, `member-${role}.json`);

export interface TokenPair {
  access_token: string;
  refresh_token: string;
}

function required(name: string): string {
  const v = process.env[name];
  if (!v) throw new Error(`${name} is not set. See e2e/README.md.`);
  return v;
}

export const env = {
  baseURL: () => required('E2E_BASE_URL').replace(/\/$/, ''),
  apiURL: () => (process.env.E2E_API_URL || required('E2E_BASE_URL')).replace(/\/$/, ''),
  orgName: () => process.env.E2E_ORG_NAME || 'Acme Robotics',
  cdpURL: () => process.env.E2E_CDP_URL,
  ignoreHttpsErrors: () => process.env.E2E_IGNORE_HTTPS_ERRORS === '1',
};

export function tokensFromSigninUrl(url: string): TokenPair {
  const hash = new URLSearchParams(url.slice(url.indexOf('#') + 1));
  const access_token = hash.get('access_token');
  const refresh_token = hash.get('refresh_token');
  if (!access_token || !refresh_token) throw new Error('E2E_SIGNIN_URL has no access_token/refresh_token fragment');
  return { access_token, refresh_token };
}

export function rawSessions(): TokenPair[] {
  const file = process.env.E2E_RAW_SESSIONS_FILE;
  if (file) return JSON.parse(readFileSync(file, 'utf8')) as TokenPair[];
  const url = process.env.E2E_SIGNIN_URL;
  if (url) return [tokensFromSigninUrl(url)];
  throw new Error('Set E2E_RAW_SESSIONS_FILE (one token pair per worker) or E2E_SIGNIN_URL. See e2e/README.md.');
}

export interface RawMember extends TokenPair {
  role: string;
  invitation_token: string | null;
}

export function rawMembers(): RawMember[] {
  const file = process.env.E2E_RAW_MEMBERS_FILE;
  return file && existsSync(file) ? (JSON.parse(readFileSync(file, 'utf8')) as RawMember[]) : [];
}

export function readJson<T>(file: string): T {
  if (!existsSync(file)) throw new Error(`${file} is missing: global setup did not run`);
  return JSON.parse(readFileSync(file, 'utf8')) as T;
}
