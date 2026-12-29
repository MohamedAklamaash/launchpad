import type { Page } from '@playwright/test';
import { expect } from './fixtures.ts';

export type IdpFault = 'wrong_audience' | 'expired' | 'bad_signature' | 'wrong_nonce' | 'wrong_issuer';

export interface GoogleIdentity {
  email: string;
  verified?: boolean;
  name?: string;
  sub?: string;
  fault?: IdpFault;
  cancel?: boolean;
}

export const idpUrl = () => process.env.E2E_GOOGLE_IDP_URL ?? '';

export const googleIdpEnabled = () => Boolean(idpUrl());

export async function continueWithGoogle(page: Page, identity: GoogleIdentity, from = '/login'): Promise<void> {
  await page.goto(from);
  await page.getByRole('button', { name: 'Continue with Google' }).click();
  await page.waitForURL(`${idpUrl()}/authorize**`);
  await expect(page.getByRole('heading', { name: 'Fake Google sign-in' })).toBeVisible();
  if (identity.cancel) {
    await page.getByRole('button', { name: 'Cancel' }).click();
    return;
  }
  await page.getByLabel('Google email').fill(identity.email);
  if (identity.name) await page.getByLabel('Google name').fill(identity.name);
  if (identity.sub) await page.getByLabel('Google subject').fill(identity.sub);
  if (identity.verified === false) await page.getByLabel('Email verified').uncheck();
  if (identity.fault) {
    await page.getByText('Misbehave').click();
    await page.getByLabel('Fault').selectOption(identity.fault);
  }
  await page.getByRole('button', { name: 'Sign in' }).click();
}

export async function expectLoginError(page: Page, code: string, message: RegExp): Promise<void> {
  await page.waitForURL(new RegExp(`/login\\?error=${code}`), { timeout: 30_000 });
  await expect(page.getByText(message).first()).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('access_token'))).toBeNull();
}
