import type { Page } from '@playwright/test';
import { api, listOf } from './api.ts';
import { expect } from './fixtures.ts';
import { accessTokenOf } from './auth-flows.ts';
import { linksIn, mailCount, waitForMail } from './mail.ts';

export const ORG_NAME = process.env.E2E_ORG_NAME || 'Acme Robotics';

export async function orgIdOf(owner: Page): Promise<string> {
  const orgs = listOf<{ id?: string; organization_id?: string; name: string }>(
    await api('/organizations', { token: await accessTokenOf(owner) }),
  );
  const org = orgs.find((o) => o.name === ORG_NAME);
  if (!org) throw new Error(`organization ${ORG_NAME} not found`);
  return (org.id ?? org.organization_id)!;
}

export async function inviteByEmail(owner: Page, email: string): Promise<string> {
  const seen = await mailCount(email);
  await owner.goto(`/dashboard/organizations/${await orgIdOf(owner)}/members`);
  await owner.getByLabel('Email', { exact: true }).fill(email);
  await owner.getByRole('button', { name: 'Invite', exact: true }).click();
  await expect(owner.getByText(`Invitation sent to ${email}`).first()).toBeVisible();
  const mail = await waitForMail(email, seen, /invited to join/i);
  const link = linksIn(mail).find((l) => l.includes('/invitations/accept'));
  if (!link) throw new Error('invitation email has no accept link');
  return link;
}
