import type { Page } from '@playwright/test';
import { expect } from './fixtures.ts';

export interface SourceIdpProfile {
  email: string;
  username?: string;
  confirmed?: boolean;
  cancel?: boolean;
}

export interface SourceIdp {
  id: 'gitlab' | 'bitbucket';
  label: string;
  url: () => string;
  authorizePath: string;
  heading: string;
  fields: { email: string; username: string };
  confirmed: string;
  allow: string;
}

export const GITLAB_IDP: SourceIdp = {
  id: 'gitlab',
  label: 'GitLab',
  url: () => process.env.E2E_GITLAB_IDP_URL ?? '',
  authorizePath: '/oauth/authorize',
  heading: 'Fake GitLab authorize',
  fields: { email: 'GitLab email', username: 'GitLab username' },
  confirmed: 'Email confirmed',
  allow: 'Authorize',
};

export const BITBUCKET_IDP: SourceIdp = {
  id: 'bitbucket',
  label: 'Bitbucket',
  url: () => process.env.E2E_BITBUCKET_IDP_URL ?? '',
  authorizePath: '/site/oauth2/authorize',
  heading: 'Fake Bitbucket authorize',
  fields: { email: 'Bitbucket email', username: 'Bitbucket nickname' },
  confirmed: 'Email confirmed',
  allow: 'Grant access',
};

export const SOURCE_IDPS = [GITLAB_IDP, BITBUCKET_IDP];

export const sourceIdpsEnabled = () => SOURCE_IDPS.every((idp) => Boolean(idp.url()));

export async function authorizeAtSourceIdp(page: Page, idp: SourceIdp, profile: SourceIdpProfile): Promise<void> {
  await page.waitForURL(`${idp.url()}${idp.authorizePath}**`);
  await expect(page.getByRole('heading', { name: idp.heading })).toBeVisible();
  if (profile.cancel) {
    await page.getByRole('button', { name: 'Cancel' }).click();
    return;
  }
  await page.getByLabel(idp.fields.email).fill(profile.email);
  if (profile.username) await page.getByLabel(idp.fields.username).fill(profile.username);
  if (profile.confirmed === false) await page.getByLabel(idp.confirmed).uncheck();
  await page.getByRole('button', { name: idp.allow }).click();
}

export async function continueWithSourceIdp(
  page: Page,
  idp: SourceIdp,
  profile: SourceIdpProfile,
  from = '/login',
): Promise<void> {
  await page.goto(from);
  await page.getByRole('button', { name: `Continue with ${idp.label}` }).click();
  await authorizeAtSourceIdp(page, idp, profile);
}
