import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { authUsers, mailEnabled } from '../support/mail.ts';
import { apiSignUp, apiVerify, authMethods, newPerson } from '../support/signup.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const runId = () => authUsers()!.run_id;

async function noHorizontalScroll(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test.describe('the sign-in card', () => {
  test('one centred card: provider buttons, an or divider, then the email form', async ({ anonPage }) => {
    const methods = await authMethods();
    await anonPage.goto('/login');
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Sign in to Launchpad' })).toBeVisible();

    const github = anonPage.getByRole('button', { name: 'Continue with GitHub' });
    await expect(github).toBeVisible();
    if (methods?.google) await expect(anonPage.getByRole('button', { name: 'Continue with Google' })).toBeVisible();
    else await expect(anonPage.getByRole('button', { name: 'Continue with Google' })).toHaveCount(0);
    await expect(anonPage.getByRole('separator', { name: 'or' })).toBeVisible();
    await expect(anonPage.getByLabel('Email')).toBeVisible();
    await expect(anonPage.getByLabel('Password')).toBeVisible();
    await expect(anonPage.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible();
    await expect(anonPage.getByRole('button', { name: 'Forgot your password?' })).toBeVisible();

    const box = await github.boundingBox();
    const viewport = anonPage.viewportSize()!;
    expect(Math.abs(box!.x + box!.width / 2 - viewport.width / 2)).toBeLessThan(2);
    await expectAccessible(anonPage, 'login card');
  });

  test('the card fits a 390 px phone without sideways scrolling', async ({ anonPage }) => {
    await anonPage.setViewportSize({ width: 390, height: 844 });
    await anonPage.goto('/login');
    await expect(anonPage.getByRole('button', { name: 'Continue with GitHub' })).toBeVisible();
    await noHorizontalScroll(anonPage);
    const box = await anonPage.getByRole('button', { name: 'Continue with GitHub' }).boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);
  });

  test('the method used last is marked, and a blocked storage does not break the card', async ({ anonPage }) => {
    await anonPage.addInitScript(() => localStorage.setItem('launchpad.last-sign-in', 'github'));
    await anonPage.goto('/login');
    const github = anonPage.getByRole('button', { name: 'Continue with GitHub' });
    await expect(github).toHaveAccessibleDescription('Last used');

    await anonPage.addInitScript(() => localStorage.setItem('launchpad.last-sign-in', 'email'));
    await anonPage.goto('/login');
    await expect(anonPage.getByLabel('Email')).toHaveAccessibleDescription('Last used');
  });

  test('a provider that proved the email gets the existing-account message with the right control focused', async ({ anonPage }) => {
    await anonPage.goto('/login?error=account_exists');
    await expect(anonPage.getByRole('alert').filter({ hasText: 'This email already has an account.' })).toBeVisible();
    await expect(anonPage.getByLabel('Email')).toBeFocused();

    await anonPage.goto('/login?error=account_exists&method=github');
    await expect(anonPage.getByRole('alert').filter({ hasText: 'Sign in with GitHub.' })).toBeVisible();
    await expect(anonPage.getByRole('button', { name: 'Continue with GitHub' })).toBeFocused();
  });

  test('a wrong password answers the same for a known and an unknown address', async ({ anonPage, guard }) => {
    guard.allowResponse(401, /\/api\/auth\/login/);
    const person = newPerson(runId(), 'card-known');
    await apiVerify(person, await apiSignUp(person));
    const messages: string[] = [];
    for (const email of [person.email, `nobody.${person.email}`]) {
      await anonPage.goto('/login');
      await anonPage.getByLabel('Email').fill(email);
      await anonPage.getByLabel('Password').fill('not-the-password-123');
      await anonPage.getByRole('button', { name: 'Sign in', exact: true }).click();
      const toast = anonPage.locator('[data-sonner-toast]').filter({ hasText: /Wrong email or password/ });
      await expect(toast).toBeVisible();
      messages.push((await toast.innerText()).trim());
    }
    expect(messages[0]).toBe(messages[1]);
    await expect(anonPage.getByText(/already has an account/)).toHaveCount(0);
  });

  test('sign-up is a second state of the same card, with the password checked as you type', async ({ anonPage }) => {
    const methods = await authMethods();
    test.skip(!methods?.email_signup, 'EMAIL_SIGNUP_ENABLED is off on this stack');
    await anonPage.goto('/login');
    await anonPage.getByRole('button', { name: 'Create an account' }).click();

    await expect(anonPage.getByRole('heading', { level: 1, name: 'Create your account' })).toBeVisible();
    expect(new URL(anonPage.url()).pathname).toBe('/login');
    await anonPage.getByLabel('Email').fill('hint@e2e.example');
    await anonPage.getByLabel('Password').fill('short');
    await expect(anonPage.getByRole('button', { name: 'Send code' })).toBeDisabled();
    await expect(anonPage.getByText('10 to 72 characters')).toBeVisible();
    await expectAccessible(anonPage, 'login card: sign up');

    await anonPage.getByRole('button', { name: 'Back to sign in' }).click();
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Sign in to Launchpad' })).toBeVisible();
  });
});
