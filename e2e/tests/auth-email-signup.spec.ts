import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { api } from '../support/api.ts';
import { env } from '../support/env.ts';
import {
  NEXT_PASSWORD,
  STRONG_PASSWORD,
  expectSignedInToDashboard,
  loginTokens,
  refreshStatus,
  signInWithPassword,
  uniqueSuffix,
} from '../support/auth-flows.ts';
import { authUsers, expectNoMail, mailCount, mailEnabled, sixDigitCode, waitForMail } from '../support/mail.ts';
import {
  EXISTING_SUBJECT,
  CODE_SUBJECT,
  apiSignUp,
  apiVerify,
  authMethods,
  claimsOf,
  finishSignUp,
  newPerson,
  openSignUp,
  organizationIds,
  signUpUntilCode,
  submitSignUp,
} from '../support/signup.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const runId = () => authUsers()!.run_id;
const wrongCodeFor = (code: string) => (code === '000000' ? '000001' : '000000');
const RESET_SUBJECT = /Reset Your Launchpad Password/;

test.beforeAll(async () => {
  const methods = await authMethods();
  test.skip(!methods?.email_signup, 'EMAIL_SIGNUP_ENABLED is off on this stack');
});

async function verifiedAccount(label: string) {
  const person = newPerson(runId(), label);
  const tokens = await apiVerify(person, await apiSignUp(person));
  return { person, tokens };
}

test.describe('sign up with email and password', () => {
  test('a new person verifies the code, chooses a password, lands on the dashboard, and the session works', async ({ anonPage }) => {
    const person = newPerson(runId(), 'signup');
    const code = await signUpUntilCode(anonPage, person);
    await expectAccessible(anonPage, 'sign-up: check your email');

    await finishSignUp(anonPage, code);
    await expectSignedInToDashboard(anonPage);

    const token = (await anonPage.evaluate(() => localStorage.getItem('access_token')))!;
    expect(claimsOf(token).org_id).toBeTruthy();
    expect(claimsOf(token).account_id).toBeTruthy();
    expect((await organizationIds(token)).length).toBeGreaterThan(0);
    expect((await loginTokens(person.email, person.password)).refresh_token).toBeTruthy();
  });

  test('the sign-up page is accessible', async ({ anonPage }) => {
    await openSignUp(anonPage);
    await expectAccessible(anonPage, 'sign-up: create your account');
  });

  test('a weak password is refused before a code is sent and by the server; a wrong code is refused', async ({ anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/auth\/authenticate-with-otp/);
    const person = newPerson(runId(), 'weak');
    await openSignUp(anonPage);
    await anonPage.getByLabel('Email').fill(person.email);
    await anonPage.getByLabel('Password').fill('short');
    await expect(anonPage.getByRole('button', { name: 'Send code' })).toBeDisabled();
    await expect(anonPage.getByText('10 to 72 characters')).toBeVisible();

    const seen = await mailCount(person.email);
    await submitSignUp(anonPage, person.email, person.password);
    const code = sixDigitCode(await waitForMail(person.email, seen, CODE_SUBJECT));

    await expect(api('/auth/authenticate-with-otp', { body: { email: person.email, otp: code, new_password: 'password123' } })).rejects.toMatchObject({ status: 400 });

    await anonPage.getByLabel('Code').fill(wrongCodeFor(code));
    await anonPage.getByRole('button', { name: 'Create account' }).click();
    await expect(anonPage.getByText(/That code is wrong or has expired/)).toBeVisible();

    await finishSignUp(anonPage, code);
    await expectSignedInToDashboard(anonPage);
  });

  test('an account that never verified cannot sign in, with any password', async ({ anonPage, guard }) => {
    guard.allowResponse(401, /\/api\/auth\/login/);
    const person = newPerson(runId(), 'unverified');
    await apiSignUp(person);

    await expect(loginTokens(person.email, person.password)).rejects.toMatchObject({ status: 401 });
    await signInWithPassword(anonPage, person.email, person.password);
    await expect(anonPage.getByText('Wrong email or password.')).toBeVisible();
    expect(await anonPage.evaluate(() => localStorage.getItem('access_token'))).toBeNull();
  });

  test('signing up again with a registered address looks the same, sends no code, and tells the owner to sign in', async ({ anonPage }) => {
    const { person } = await verifiedAccount('dupe');
    const fresh = newPerson(runId(), 'fresh');
    const first = await fetch(`${env.apiURL()}/api/auth/signup`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: fresh.email, user_name: fresh.userName }),
    });
    const second = await fetch(`${env.apiURL()}/api/auth/signup`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: person.email, user_name: 'someone-else' }),
    });
    expect(second.status).toBe(first.status);
    expect(await second.json()).toEqual(await first.json());

    const seen = await mailCount(person.email);
    await openSignUp(anonPage);
    await submitSignUp(anonPage, person.email, STRONG_PASSWORD);
    const mail = await waitForMail(person.email, seen, EXISTING_SUBJECT);
    expect(mail.text).not.toMatch(/\b\d{6}\b/);
    expect(mail.text).toMatch(/sign in/i);
    await expect(anonPage.getByRole('heading', { name: 'Check your email' })).toBeVisible();

    await expect(loginTokens(person.email, person.password)).resolves.toBeTruthy();
  });

  test('asking again for an unverified address sends a new code and only the newest works', async () => {
    const person = newPerson(runId(), 'resend');
    const first = await apiSignUp(person);
    const second = await apiSignUp(person);
    if (first !== second) {
      await expect(api('/auth/authenticate-with-otp', { body: { email: person.email, otp: first, new_password: person.password } })).rejects.toMatchObject({ status: 400 });
    }
    expect((await apiVerify(person, second)).refresh_token).toBeTruthy();
  });

  test('a code from the sign-up mail does not verify through the emailed-link GET form', async () => {
    const person = newPerson(runId(), 'getlink');
    const code = await apiSignUp(person);
    const res = await fetch(`${env.apiURL()}/api/auth/authenticate-with-otp?email=${encodeURIComponent(person.email)}&otp=${code}`);
    expect(res.status).toBe(400);
    expect((await apiVerify(person, code)).access_token).toBeTruthy();
  });
});

test.describe('a self-signed-up account behaves like any password account', () => {
  test('ten wrong passwords lock the address out, even for the right password', async () => {
    const { person } = await verifiedAccount('lock');
    for (let i = 0; i < 10; i++) {
      await expect(loginTokens(person.email, `wrong-guess-${i}`)).rejects.toMatchObject({ status: 401 });
    }
    await expect(loginTokens(person.email, person.password)).rejects.toMatchObject({ status: 429 });
  });

  test('forgot and reset work, and the old password and old sessions stop working', async () => {
    const { person, tokens } = await verifiedAccount('reset');
    const seen = await mailCount(person.email);
    await api('/auth/forgot-password', { body: { email: person.email } });
    const code = sixDigitCode(await waitForMail(person.email, seen, RESET_SUBJECT));
    const { token } = await api<{ token: string }>('/auth/verify-reset-otp', { body: { email: person.email, otp: code } });
    await api('/auth/reset-password', { body: { token, newPassword: NEXT_PASSWORD } });

    expect(await refreshStatus(tokens.refresh_token)).toBe(401);
    await expect(loginTokens(person.email, person.password)).rejects.toMatchObject({ status: 401 });
    expect((await loginTokens(person.email, NEXT_PASSWORD)).refresh_token).toBeTruthy();
  });

  test('changing the password signs out other sessions and keeps the new session', async () => {
    const { person, tokens } = await verifiedAccount('change');
    const other = await loginTokens(person.email, person.password);
    await api('/auth/update-password', { token: tokens.access_token, body: { oldPassword: person.password, newPassword: NEXT_PASSWORD } });

    expect(await refreshStatus(other.refresh_token)).toBe(401);
    await expect(loginTokens(person.email, person.password)).rejects.toMatchObject({ status: 401 });
    expect((await loginTokens(person.email, NEXT_PASSWORD)).refresh_token).toBeTruthy();
  });

  test('signing out revokes the refresh token', async () => {
    const { person } = await verifiedAccount('signout');
    const session = await loginTokens(person.email, person.password);
    await api('/auth/revoke', { token: session.access_token, body: { refreshToken: session.refresh_token } });
    expect(await refreshStatus(session.refresh_token)).toBe(401);
  });

  test('a forgotten-password request for an address that never verified sends no reset code', async () => {
    const person = newPerson(runId(), 'forgot-unverified');
    await apiSignUp(person);
    const seen = await mailCount(person.email);
    await api('/auth/forgot-password', { body: { email: person.email } });
    await expectNoMail(person.email, seen);
  });
});

test('the sign-up mail and the code have the shape the suite relies on', async () => {
  const person = newPerson(`${uniqueSuffix(runId())}`, 'shape');
  const seen = await mailCount(person.email);
  await api('/auth/signup', { body: { email: person.email, user_name: person.userName } });
  const mail = await waitForMail(person.email, seen, CODE_SUBJECT);
  expect(mail.text).toMatch(/\b\d{6}\b/);
  expect(mail.text).not.toContain('localhost');
});
