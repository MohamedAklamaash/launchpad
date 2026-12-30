import type { Page } from '@playwright/test';
import { expect } from './fixtures.ts';

export interface GithubAccount {
  login: string;
  email?: string;
  verified?: boolean;
  cancel?: boolean;
}

export const githubIdpUrl = () => process.env.E2E_GITHUB_IDP_URL ?? '';

export const githubIdpEnabled = () => Boolean(githubIdpUrl());

export async function authorizeAtGithub(page: Page, account: GithubAccount): Promise<void> {
  await page.waitForURL(`${githubIdpUrl()}/login/oauth/authorize**`);
  await expect(page.getByRole('heading', { name: 'Fake GitHub authorize' })).toBeVisible();
  if (account.cancel) {
    await page.getByRole('button', { name: 'Cancel' }).click();
    return;
  }
  await page.getByLabel('GitHub login').fill(account.login);
  if (account.email) await page.getByLabel('GitHub email').fill(account.email);
  if (account.verified === false) await page.getByLabel('Email verified').uncheck();
  await page.getByRole('button', { name: 'Authorize' }).click();
}

export async function continueWithGithub(page: Page, account: GithubAccount): Promise<void> {
  await page.goto('/login');
  await page.getByRole('button', { name: 'Continue with GitHub' }).click();
  await authorizeAtGithub(page, account);
}
