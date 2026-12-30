import { existsSync, readFileSync } from 'node:fs';
import { STATE_DIR } from './env.ts';
import { resolve } from 'node:path';

export interface Mail {
  id: number;
  to: string[];
  subject: string;
  text: string;
  html: string;
  date: string;
}

export const mailEnabled = () => Boolean(process.env.E2E_MAIL_URL);

async function messagesTo(address: string): Promise<Mail[]> {
  const res = await fetch(`${process.env.E2E_MAIL_URL}/messages?to=${encodeURIComponent(address)}`);
  if (!res.ok) throw new Error(`mail sink answered ${res.status}`);
  return (await res.json()) as Mail[];
}

export async function mailCount(address: string): Promise<number> {
  return (await messagesTo(address)).length;
}

export async function mailsSince(address: string, seen: number): Promise<Mail[]> {
  return (await messagesTo(address)).slice(seen);
}

export async function waitForMail(address: string, seen: number, subject: RegExp, timeoutMs = 30_000): Promise<Mail> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const found = (await mailsSince(address, seen)).find((m) => subject.test(m.subject));
    if (found) return found;
    if (Date.now() > deadline) throw new Error(`no mail to ${address} matching ${subject} within ${timeoutMs} ms`);
    await new Promise((r) => setTimeout(r, 500));
  }
}

export async function expectNoMail(address: string, seen: number, waitMs = 4_000): Promise<void> {
  await new Promise((r) => setTimeout(r, waitMs));
  const extra = await mailsSince(address, seen);
  if (extra.length) throw new Error(`unexpected mail to ${address}: ${extra.map((m) => m.subject).join(', ')}`);
}

export function linksIn(mail: Mail): string[] {
  return [...mail.html.matchAll(/href="([^"]+)"/g)].map((m) => m[1]!.replaceAll('&amp;', '&'));
}

export function sixDigitCode(mail: Mail): string {
  const code = /\b(\d{6})\b/.exec(mail.text)?.[1];
  if (!code) throw new Error(`no 6-digit code in "${mail.subject}": ${mail.text.slice(0, 200)}`);
  return code;
}

export interface AuthUser {
  email: string;
  user_name: string;
  access_token: string;
  refresh_token: string;
}

export interface AuthUsers {
  run_id: string;
  users: Record<'newbie' | 'existing' | 'wrong' | 'member' | 'github' | 'expired' | 'retry' | 'legacy', AuthUser>;
  expired_token: string;
}

export function authUsers(): AuthUsers | null {
  const file = resolve(STATE_DIR, 'raw-auth-users.json');
  if (!existsSync(file)) return null;
  const text = readFileSync(file, 'utf8').trim();
  return text ? JSON.parse(text) : null;
}
