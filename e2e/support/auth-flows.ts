import type { Page } from '@playwright/test';
import { api, listOf } from './api.ts';
import { expect } from './fixtures.ts';
import { type Mail, linksIn, mailCount, waitForMail } from './mail.ts';

export const STRONG_PASSWORD = 'correct-horse-battery-1';
export const NEXT_PASSWORD = 'another-long-passphrase-2';

export async function accessTokenOf(page: Page): Promise<string> {
  if (page.url() === 'about:blank') await page.goto('/dashboard');
  const token = await page.evaluate(() => localStorage.getItem('access_token'));
  if (!token) throw new Error('page is not signed in');
  return token;
}

export async function firstInfraId(token: string): Promise<string> {
  const infra = listOf<{ id: string }>(await api('/infrastructures/', { token }))[0];
  if (!infra) throw new Error('the demo organization has no infrastructure: run the demo seed');
  return infra.id;
}

export async function inviteLegacyUser(ownerToken: string, email: string, userName: string, infraId: string): Promise<Mail> {
  const seen = await mailCount(email);
  await api('/auth/register', {
    token: ownerToken,
    body: { email, password: 'temporary-pass-9', user_name: userName, infra_id: infraId, role: 'user' },
  });
  return waitForMail(email, seen, /Authenticate to Launchpad/);
}

export function activationLink(mail: Mail): string {
  const link = linksIn(mail).find((l) => l.includes('/auth/authenticate-with-otp'));
  if (!link) throw new Error('invitation email has no activation link');
  return link;
}

export async function signInWithPassword(page: Page, email: string, password: string): Promise<void> {
  await page.goto('/login');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
}

export async function expectSignedInToDashboard(page: Page): Promise<void> {
  await page.waitForURL(/\/dashboard/, { timeout: 30_000 });
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
}

export interface PasswordAccount {
  email: string;
  userName: string;
  password: string;
}

export const uniqueSuffix = (runId: string) => `${runId}-${Date.now().toString(36)}${Math.floor(Math.random() * 1e4).toString(36)}`;

export async function freshPasswordAccount(owner: string, runId: string, label: string, email?: string): Promise<PasswordAccount> {
  const suffix = uniqueSuffix(runId);
  const account = { email: email ?? `${label}.${suffix}@e2e.example`, userName: `${label}-${suffix}`, password: STRONG_PASSWORD };
  const mail = await inviteLegacyUser(owner, account.email, account.userName, await firstInfraId(owner));
  const otp = new URL(activationLink(mail)).searchParams.get('otp');
  await api('/auth/authenticate-with-otp', { body: { email: account.email, otp, new_password: account.password } });
  return account;
}

export async function loginTokens(email: string, password: string): Promise<{ access_token: string; refresh_token: string }> {
  const r = await api<Record<string, string>>('/auth/login', { body: { email, password } });
  return { access_token: r.access_token ?? r.accessToken!, refresh_token: r.refresh_token ?? r.refreshToken! };
}

export async function refreshStatus(token: string): Promise<number> {
  try {
    await api('/auth/refresh', { body: { token } });
    return 200;
  } catch (e) {
    return (e as { status?: number }).status ?? 0;
  }
}

export async function requestResetCode(page: Page, email: string): Promise<void> {
  await page.goto('/login');
  await page.getByRole('button', { name: 'Forgot your password?' }).click();
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Send code' }).click();
  await expect(page.getByRole('heading', { name: 'Enter the code' })).toBeVisible();
}
