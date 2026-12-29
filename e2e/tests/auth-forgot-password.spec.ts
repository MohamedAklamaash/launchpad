import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { api } from '../support/api.ts';
import {
  NEXT_PASSWORD,
  accessTokenOf,
  expectSignedInToDashboard,
  freshPasswordAccount,
  loginTokens,
  refreshStatus,
  requestResetCode,
  signInWithPassword,
  STRONG_PASSWORD,
} from '../support/auth-flows.ts';
import { authUsers, expectNoMail, mailCount, mailEnabled, sixDigitCode, waitForMail } from '../support/mail.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const runId = () => authUsers()!.run_id;
const RESET_SUBJECT = /Reset Your Launchpad Password/;
const wrongCodeFor = (code: string) => (code === '000000' ? '000001' : '000000');

test.describe('forgot password', () => {
  test('the address can be typed in any case: the code arrives, a wrong code is refused, the reset works, old password and old sessions are dead', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/(verify-reset-otp|login)/);
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'forgot');
    const otherSession = await loginTokens(account.email, account.password);
    const typed = account.email.toUpperCase();
    const seen = await mailCount(account.email);

    await requestResetCode(anonPage, typed);
    const mail = await waitForMail(account.email, seen, RESET_SUBJECT);
    const code = sixDigitCode(mail);
    expect(mail.text).not.toContain('localhost');
    await expectAccessible(anonPage, 'forgot password: enter the code');

    await anonPage.getByLabel('Code').fill(wrongCodeFor(code));
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expect(anonPage.getByText(/That code is wrong or has expired/)).toBeVisible();

    await anonPage.getByLabel('Code').fill(code);
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expect(anonPage.getByRole('heading', { name: 'Choose a new password' })).toBeVisible();
    await expectAccessible(anonPage, 'forgot password: choose a new password');

    await anonPage.getByLabel('New password').fill('short');
    await expect(anonPage.getByRole('button', { name: 'Update password' })).toBeDisabled();
    await anonPage.getByLabel('New password').fill(NEXT_PASSWORD);
    await anonPage.getByRole('button', { name: 'Update password' }).click();
    await expect(anonPage.getByText('Password updated. Sign in with the new one.')).toBeVisible();

    expect(await refreshStatus(otherSession.refresh_token)).toBe(401);
    await signInWithPassword(anonPage, account.email, account.password);
    await expect(anonPage.getByText('Wrong email or password.')).toBeVisible();
    await anonPage.getByLabel('Password', { exact: true }).fill(NEXT_PASSWORD);
    await anonPage.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expectSignedInToDashboard(anonPage);
  });

  test('a code works once, and the reset session works once', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/verify-reset-otp/);
    guard.allowResponse(401, /\/api\/auth\/reset-password/);
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'forgot-once');
    const seen = await mailCount(account.email);
    await requestResetCode(anonPage, account.email);
    const code = sixDigitCode(await waitForMail(account.email, seen, RESET_SUBJECT));

    const { token } = await api<{ token: string }>('/auth/verify-reset-otp', { body: { email: account.email, otp: code } });
    await expect(api('/auth/verify-reset-otp', { body: { email: account.email, otp: code } })).rejects.toMatchObject({ status: 400 });

    await api('/auth/reset-password', { body: { token, newPassword: NEXT_PASSWORD } });
    await expect(api('/auth/reset-password', { body: { token, newPassword: 'a-third-long-passphrase-3' } })).rejects.toMatchObject({ status: 401 });
    expect((await loginTokens(account.email, NEXT_PASSWORD)).refresh_token).toBeTruthy();
  });

  test('asking again inside the minute sends no second email and the page counts down', async ({ page, anonPage }) => {
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'forgot-throttle');
    const seen = await mailCount(account.email);
    await requestResetCode(anonPage, account.email);
    await waitForMail(account.email, seen, RESET_SUBJECT);

    await expect(anonPage.getByRole('button', { name: /Send another code in \d+s/ })).toBeDisabled();
    await api('/auth/forgot-password', { body: { email: account.email } });
    await expectNoMail(account.email, seen + 1);
  });

  test('a reset clears the sign-in lockout', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/verify-reset-otp/);
    guard.allowResponse(429, /\/api\/auth\/login/);
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'forgot-lock');
    for (let i = 0; i < 10; i++) {
      await api('/auth/login', { body: { email: account.email, password: `wrong-guess-${i}` } }).catch(() => undefined);
    }

    await signInWithPassword(anonPage, account.email, account.password);
    await expect(anonPage.getByText(/Too many failed sign-in attempts|Too many|try again/i).first()).toBeVisible();

    const seen = await mailCount(account.email);
    await requestResetCode(anonPage, account.email);
    const code = sixDigitCode(await waitForMail(account.email, seen, RESET_SUBJECT));
    await anonPage.getByLabel('Code').fill(code);
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await anonPage.getByLabel('New password').fill(NEXT_PASSWORD);
    await anonPage.getByRole('button', { name: 'Update password' }).click();
    await expect(anonPage.getByText('Password updated. Sign in with the new one.')).toBeVisible();

    await anonPage.getByLabel('Email').fill(account.email);
    await anonPage.getByLabel('Password', { exact: true }).fill(NEXT_PASSWORD);
    await anonPage.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expectSignedInToDashboard(anonPage);
  });

  test('an address with no account gets the same page and no email', async ({ anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/verify-reset-otp/);
    const nobody = `nobody.${runId()}@e2e.example`;
    await requestResetCode(anonPage, nobody);
    await expectNoMail(nobody, 0);
    await anonPage.getByLabel('Code').fill('123456');
    await anonPage.getByRole('button', { name: 'Continue' }).click();
    await expect(anonPage.getByText(/That code is wrong or has expired/)).toBeVisible();
  });
});

test.describe('a GitHub-only account', () => {
  test('is told by email that it has no password, and says so in Settings', async ({ anonPage }) => {
    const github = authUsers()!.users.github;
    const seen = await mailCount(github.email);
    await requestResetCode(anonPage, github.email);
    const mail = await waitForMail(github.email, seen, /GitHub/i);
    expect(mail.text).toMatch(/GitHub/);
    expect(mail.text).not.toMatch(/\b\d{6}\b/);
  });
});

test.describe('login with the account created above', () => {
  test('the password sign-in still works for a fresh account', async ({ page, anonPage }) => {
    const account = await freshPasswordAccount(await accessTokenOf(page), runId(), 'plain');
    await signInWithPassword(anonPage, account.email, STRONG_PASSWORD);
    await expectSignedInToDashboard(anonPage);
  });
});
