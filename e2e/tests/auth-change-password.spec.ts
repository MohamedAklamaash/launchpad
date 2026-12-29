import { test, expect } from '../support/fixtures.ts';
import {
  NEXT_PASSWORD,
  STRONG_PASSWORD,
  accessTokenOf,
  expectSignedInToDashboard,
  freshPasswordAccount,
  loginTokens,
  refreshStatus,
  signInWithPassword,
} from '../support/auth-flows.ts';
import { authUsers, mailEnabled } from '../support/mail.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const runId = () => authUsers()!.run_id;

async function openChangePassword(page: import('@playwright/test').Page) {
  await page.goto('/dashboard/settings');
  await page.getByRole('button', { name: 'Change password' }).click();
  await expect(page.getByLabel('Current password')).toBeVisible();
}

async function fillForm(page: import('@playwright/test').Page, current: string, next: string, confirm = next) {
  await page.getByLabel('Current password').fill(current);
  await page.getByLabel('New password', { exact: true }).fill(next);
  await page.getByLabel('Confirm new password').fill(confirm);
}

const submit = (page: import('@playwright/test').Page) => page.getByRole('button', { name: 'Change password' });

test.describe('change password in Settings', () => {
  test('wrong current password, policy errors and a mismatch are all explained; nothing changes', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/update-password/);
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'chg-errors');
    await signInWithPassword(anonPage, account.email, account.password);
    await expectSignedInToDashboard(anonPage);
    await openChangePassword(anonPage);

    await fillForm(anonPage, 'not-my-password-1', NEXT_PASSWORD);
    await submit(anonPage).click();
    await expect(anonPage.getByRole('alert').filter({ hasText: 'The current password is wrong' })).toBeVisible();

    await fillForm(anonPage, account.password, 'short');
    await expect(submit(anonPage)).toBeDisabled();
    await expect(anonPage.getByText('10 to 72 characters').first()).toBeVisible();

    await fillForm(anonPage, account.password, account.email);
    await expect(submit(anonPage)).toBeDisabled();

    await fillForm(anonPage, account.password, NEXT_PASSWORD, 'something-else-entirely');
    await expect(anonPage.getByText('The two passwords do not match.')).toBeVisible();
    await expect(submit(anonPage)).toBeDisabled();

    await fillForm(anonPage, account.password, 'password1234');
    await submit(anonPage).click();
    await expect(anonPage.getByRole('alert').filter({ hasText: /most commonly used passwords/ })).toBeVisible();

    await fillForm(anonPage, account.password, account.password);
    await submit(anonPage).click();
    await expect(anonPage.getByRole('alert').filter({ hasText: 'must be different from the current one' })).toBeVisible();

    expect((await loginTokens(account.email, account.password)).refresh_token).toBeTruthy();
  });

  test('a successful change signs every other session out and keeps this browser signed in', async ({ page, anonPage }) => {
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'chg-ok');
    const elsewhere = await loginTokens(account.email, account.password);
    await signInWithPassword(anonPage, account.email, account.password);
    await expectSignedInToDashboard(anonPage);
    await openChangePassword(anonPage);

    await fillForm(anonPage, account.password, NEXT_PASSWORD);
    await submit(anonPage).click();
    await expect(anonPage.getByRole('status').filter({ hasText: 'Password changed' })).toBeVisible();

    expect(await refreshStatus(elsewhere.refresh_token)).toBe(401);
    await anonPage.reload();
    await expect(anonPage.getByRole('navigation', { name: 'Main' })).toBeVisible();
    await expect(anonPage).toHaveURL(/\/dashboard\/settings/);

    await expect(loginTokens(account.email, account.password)).rejects.toMatchObject({ status: 401 });
    expect((await loginTokens(account.email, NEXT_PASSWORD)).refresh_token).toBeTruthy();
    expect(STRONG_PASSWORD).not.toBe(NEXT_PASSWORD);
  });

  test('a GitHub-only account is told it has no password to change', async ({ anonPage, guard }) => {
    guard.allowResponse(404, /\/api\/auth\/update-password/);
    const github = authUsers()!.users.github;
    const hash = new URLSearchParams({ access_token: github.access_token, refresh_token: github.refresh_token });
    await anonPage.goto(`/auth/callback#${hash}`);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto('/dashboard/settings');

    await expect(anonPage.getByText(/signs in with GitHub/i).first()).toBeVisible();
  });
});
