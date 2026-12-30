import type { Page } from '@playwright/test';
import { api, listOf } from './api.ts';
import { expect } from './fixtures.ts';
import { STRONG_PASSWORD, uniqueSuffix } from './auth-flows.ts';
import { mailCount, sixDigitCode, waitForMail } from './mail.ts';
import { env } from './env.ts';

export const CODE_SUBJECT = /Your Launchpad verification code/;
export const EXISTING_SUBJECT = /Someone tried to sign up with your email/;

export interface Methods {
  github: boolean;
  google: boolean;
  email_signup: boolean;
  methods?: { id: string; label: string; login_path: string }[];
}

export async function authMethods(): Promise<Methods | null> {
  try {
    const res = await fetch(`${env.apiURL()}/api/auth/methods`);
    return res.ok ? ((await res.json()) as Methods) : null;
  } catch {
    return null;
  }
}

export interface Claims {
  sub: string;
  email?: string;
  org_id?: string;
  account_id?: string;
}

export function claimsOf(token: string): Claims {
  return JSON.parse(Buffer.from(token.split('.')[1] ?? '', 'base64url').toString('utf8')) as Claims;
}

export interface NewPerson {
  email: string;
  userName: string;
  password: string;
}

export function newPerson(runId: string, label: string): NewPerson {
  const suffix = uniqueSuffix(runId);
  return { email: `${label}.${suffix}@e2e.example`, userName: `${label}-${suffix}`, password: STRONG_PASSWORD };
}

export async function openSignUp(page: Page, path = '/login'): Promise<void> {
  await page.goto(path);
  await page.getByRole('button', { name: 'Create an account' }).click();
  await expect(page.getByRole('heading', { name: 'Create your account' })).toBeVisible();
}

export async function submitSignUp(page: Page, email: string, userName: string): Promise<void> {
  await page.getByLabel('Name').fill(userName);
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Send verification code' }).click();
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible();
}

export async function finishSignUp(page: Page, code: string, password: string): Promise<void> {
  await page.getByLabel('Code').fill(code);
  await page.getByLabel('Choose a password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();
}

export async function signUpUntilCode(page: Page, person: NewPerson, path = '/login'): Promise<string> {
  const seen = await mailCount(person.email);
  await openSignUp(page, path);
  await submitSignUp(page, person.email, person.userName);
  return sixDigitCode(await waitForMail(person.email, seen, CODE_SUBJECT));
}

export async function apiSignUp(person: NewPerson): Promise<string> {
  const seen = await mailCount(person.email);
  await api('/auth/signup', { body: { email: person.email, user_name: person.userName } });
  return sixDigitCode(await waitForMail(person.email, seen, CODE_SUBJECT));
}

export async function apiVerify(person: NewPerson, code: string): Promise<{ access_token: string; refresh_token: string }> {
  const r = await api<Record<string, string>>('/auth/authenticate-with-otp', {
    body: { email: person.email, otp: code, new_password: person.password },
  });
  return { access_token: r.access_token ?? r.accessToken!, refresh_token: r.refresh_token ?? r.refreshToken! };
}

export async function organizationIds(token: string): Promise<string[]> {
  const orgs = listOf<{ id?: string; organization_id?: string }>(await api('/organizations', { token }));
  return orgs.map((o) => (o.id ?? o.organization_id)!).sort();
}
